# -*- coding: utf-8 -*-
import argparse
import os
import sys
from typing import Dict, List, Sequence, Set

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import data.tushare_sync as tushare_sync
from data.db import get_conn
from data.tushare_sync import (
    get_tushare_stock_basic,
    sync_tushare_financial_reports,
    sync_tushare_stock_basics,
)


def _batched(items: Sequence[str], size: int) -> List[List[str]]:
    return [list(items[idx:idx + size]) for idx in range(0, len(items), size)]


def _load_distinct_codes(table_name: str) -> Set[str]:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT DISTINCT code FROM {table_name}")
            return {row[0] for row in cur.fetchall()}


def _get_target_codes(scope: str) -> List[str]:
    live_codes = set(get_tushare_stock_basic(limit=0)["ts_code"].tolist())
    if scope == "all":
        return sorted(live_codes)

    daily_codes = _load_distinct_codes("daily_kline")
    return sorted(code for code in daily_codes if code in live_codes)


def _snapshot_status(target_codes: Sequence[str]) -> Dict[str, int]:
    target_set = set(target_codes)
    basic_codes = _load_distinct_codes("stock_basic_snapshot")
    financial_codes = _load_distinct_codes("financial_report")
    share_codes = _load_distinct_codes("share_structure")
    return {
        "target_codes": len(target_set),
        "basic_codes": len(target_set & basic_codes),
        "financial_codes": len(target_set & financial_codes),
        "share_codes": len(target_set & share_codes),
        "missing_basic": len(target_set - basic_codes),
        "missing_financial": len(target_set - financial_codes),
        "missing_share": len(target_set - share_codes),
    }


def main():
    parser = argparse.ArgumentParser(description="修复并补齐当前本地 MySQL 市场数据")
    parser.add_argument("--scope", choices=["current", "all"], default="current", help="修复当前日线宇宙或全市场")
    parser.add_argument("--start", default="20230101", help="财务补库起始日期 YYYYMMDD")
    parser.add_argument("--end", default="20251231", help="财务补库结束日期 YYYYMMDD")
    parser.add_argument("--batch-size", type=int, default=50, help="每批补库股票数")
    parser.add_argument("--financial-sleep", type=float, default=0.2, help="财务接口单次调用后的等待秒数")
    parser.add_argument("--skip-financial", action="store_true", help="跳过财务和股本补库")
    parser.add_argument("--skip-basic-refresh", action="store_true", help="跳过基础快照刷新")
    parser.add_argument("--dry-run", action="store_true", help="只打印修复计划，不执行")
    args = parser.parse_args()

    tushare_sync.FINANCIAL_SLEEP_SECONDS = max(float(args.financial_sleep), 0.0)

    target_codes = _get_target_codes(args.scope)
    if not target_codes:
        print("未找到可修复的目标股票。")
        return

    initial = _snapshot_status(target_codes)
    print("修复目标概况")
    print(initial)
    print({"financial_sleep": tushare_sync.FINANCIAL_SLEEP_SECONDS, "batch_size": args.batch_size})

    if args.dry_run:
        return

    if not args.skip_financial:
        basic_codes = _load_distinct_codes("stock_basic_snapshot")
        financial_codes = _load_distinct_codes("financial_report")
        share_codes = _load_distinct_codes("share_structure")
        repair_financial_codes = sorted(
            code for code in target_codes
            if code not in financial_codes or code not in share_codes or code not in basic_codes
        )
        batches = _batched(repair_financial_codes, max(args.batch_size, 1))
        total_batches = len(batches)
        for idx, batch in enumerate(batches, start=1):
            print(f"财务/股本修复批次 {idx}/{total_batches} | 股票数 {len(batch)}")
            sync_tushare_financial_reports(
                start_date=args.start,
                end_date=args.end,
                stock_list=batch,
                include_share=True,
            )

    if not args.skip_basic_refresh:
        print(f"刷新基础快照 | 股票数 {len(target_codes)}")
        sync_tushare_stock_basics(
            start_date=args.start,
            end_date=args.end,
            stock_list=target_codes,
            enrich_from_db=True,
        )

    final_status = _snapshot_status(target_codes)
    print("修复完成")
    print(final_status)


if __name__ == "__main__":
    main()