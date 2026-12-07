#!/usr/bin/env python3
# coding=utf-8
"""
把 TrendRadar 当天最新一次抓取的全量热榜导出为固定路径 JSON。

数据来源：output/news/<YYYY-MM-DD>.db 的 SQLite 快照
输出路径：output/latest_hotlist.json（每次覆盖）

对每个平台取其"最近一次成功抓取"的在榜条目，不做关键词过滤，
过滤与选题交给下游消费方处理。仅依赖标准库，便于在 Actions 里直接跑。

用法：
    python scripts/export_latest_json.py
    python scripts/export_latest_json.py --date 2026-12-07
    python scripts/export_latest_json.py --data-dir output --out output/latest_hotlist.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

CST = timezone(timedelta(hours=8))

# 每个平台取各自最近一次抓取快照（而非全场同一次），
# 这样个别平台这次抓失败时仍会给出它上一次的榜单，不会整块消失。
LATEST_SNAPSHOT_SQL = """
SELECT
    ni.platform_id AS platform_id,
    ni.title       AS title,
    ni.url         AS url,
    ni.mobile_url  AS mobile_url,
    rh.rank        AS rank,
    rh.created_at  AS created_at
FROM rank_history rh
JOIN news_items ni ON ni.id = rh.news_item_id
WHERE rh.created_at = (
    SELECT MAX(rh2.created_at)
    FROM rank_history rh2
    JOIN news_items ni2 ON ni2.id = rh2.news_item_id
    WHERE ni2.platform_id = ni.platform_id
)
ORDER BY ni.platform_id, rh.rank, ni.title
"""


def pick_db(data_dir: Path, date: str | None) -> Path:
    news_dir = data_dir / "news"
    if not news_dir.is_dir():
        raise SystemExit(f"[export] 数据目录不存在: {news_dir}")

    if date:
        candidate = news_dir / f"{date}.db"
        if not candidate.is_file():
            raise SystemExit(f"[export] 指定日期的数据库不存在: {candidate}")
        return candidate

    today = datetime.now(CST).strftime("%Y-%m-%d")
    candidate = news_dir / f"{today}.db"
    if candidate.is_file():
        return candidate

    dbs = sorted(p for p in news_dir.glob("*.db") if p.is_file())
    if not dbs:
        raise SystemExit(f"[export] {news_dir} 下没有任何 .db 文件")
    print(f"[export] 未找到今日数据库，回退到最新文件: {dbs[-1].name}", file=sys.stderr)
    return dbs[-1]


def build_payload(db_path: Path) -> dict:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        platforms = [
            (row["id"], row["name"])
            for row in conn.execute("SELECT id, name FROM platforms ORDER BY rowid")
        ]
        rows = conn.execute(LATEST_SNAPSHOT_SQL).fetchall()
    finally:
        conn.close()

    name_by_id = dict(platforms)
    grouped: dict[str, list[dict]] = {pid: [] for pid, _ in platforms}
    latest_stamp = ""

    for row in rows:
        pid = row["platform_id"]
        grouped.setdefault(pid, []).append(
            {
                "rank": row["rank"],
                "title": row["title"],
                "url": row["url"] or row["mobile_url"] or "",
                # newsnow 接口本身不返回热度值，字段保留为 null 以固定 schema
                "hot_value": None,
            }
        )
        stamp = row["created_at"] or ""
        if stamp > latest_stamp:
            latest_stamp = stamp

    if not latest_stamp:
        latest_stamp = datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")

    platform_blocks = []
    empty_platforms = []
    for pid, name in platforms:
        items = grouped.get(pid, [])
        if not items:
            empty_platforms.append(pid)
            continue
        platform_blocks.append(
            {
                "id": pid,
                "name": name,
                "count": len(items),
                "items": items,
            }
        )

    total = sum(block["count"] for block in platform_blocks)
    return {
        "updated_at": f"{latest_stamp}+08:00",
        "total_items": total,
        "platform_count": len(platform_blocks),
        "empty_platforms": empty_platforms,
        "platforms": platform_blocks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 TrendRadar 最新全量热榜为固定路径 JSON")
    parser.add_argument("--data-dir", default="output", help="TrendRadar 数据目录（默认 output）")
    parser.add_argument("--out", default="output/latest_hotlist.json", help="输出文件路径")
    parser.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD（默认取今天）")
    args = parser.parse_args()

    data_dir = Path(args.data_dir)
    db_path = pick_db(data_dir, args.date)
    payload = build_payload(db_path)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        f"[export] {db_path.name} -> {out_path.as_posix()} | "
        f"{payload['platform_count']} 个平台 / {payload['total_items']} 条 | "
        f"updated_at={payload['updated_at']}"
    )
    if payload["empty_platforms"]:
        print(f"[export] 本次无数据的平台: {', '.join(payload['empty_platforms'])}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
