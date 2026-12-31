"""命令行同步入口：python -m bing_wallpapers.sync_cli --days 8 --markets zh-CN,en-US"""

from __future__ import annotations

import argparse
import logging
import sys

from . import collector, db
from .config import DEFAULT_DAYS, DEFAULT_MARKETS, MARKETS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取 Bing 全球每日壁纸到本地 SQLite 与图片缓存")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help="最近几天（1~8，默认 8）")
    parser.add_argument("--date", type=str, default=None, help="只同步指定日期 YYYY-MM-DD（最近 8 天内）")
    parser.add_argument(
        "--markets",
        type=str,
        default=",".join(DEFAULT_MARKETS),
        help=f"市场代码逗号分隔，可用: {','.join(MARKETS)}",
    )
    parser.add_argument("--check-robots", action="store_true", help="抓取前校验 bing.com/robots.txt")
    parser.add_argument("--verbose", action="store_true", help="输出详细日志")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if args.check_robots:
        collector.RESPECT_ROBOTS = True

    db.init_db()
    markets = [m.strip() for m in args.markets.split(",") if m.strip()]
    invalid = [m for m in markets if m not in MARKETS]
    if invalid:
        print(f"错误：未知市场代码 {invalid}；可用市场：{', '.join(MARKETS)}", file=sys.stderr)
        return 2

    if args.date:
        try:
            collector.resolve_date_idx(args.date)
        except (ValueError, collector.CollectorError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2

    result = collector.sync(args.days, markets, progress=print, target_date=args.date)
    print(
        f"同步完成：处理 {result['fetched']} 张，新增 {result['inserted']} 张，"
        f"失败 {result['errors']} 次；数据库 {db.stats()['total_images']} 张"
    )
    return 0 if result["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
