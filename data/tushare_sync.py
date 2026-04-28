# -*- coding: utf-8 -*-
"""Tushare 数据同步到 MySQL。"""
from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import pandas as pd

from data.db import (
    get_conn,
    ensure_market_sync_tables,
    save_daily_klines,
    save_financial_reports,
    save_share_structures,
    save_stock_basic_snapshots,
)
from data.tushare_client import get_tushare_pro, get_tushare_status, has_tushare_token


DAILY_SLEEP_SECONDS = 0.35
FINANCIAL_SLEEP_SECONDS = 0.80
API_RETRY_TIMES = 3
API_RETRY_DELAY_SECONDS = 2.0


def _to_float(value, default: float = 0.0) -> float:
    try:
        if value in (None, "") or pd.isna(value):
            return default
        return float(value)
    except Exception:
        return default


def _normalize_date(value) -> Optional[str]:
    if value in (None, "", 0) or pd.isna(value):
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _json_ready(value):
    if isinstance(value, dict):
        return {str(k): _json_ready(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_ready(v) for v in value]
    if isinstance(value, tuple):
        return [_json_ready(v) for v in value]
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    if pd.isna(value):
        return None
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def _loads_json(value) -> Dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        return json.loads(value)
    except Exception:
        return {}


def _batched(items: Sequence[str], size: int = 200):
    for idx in range(0, len(items), size):
        yield items[idx:idx + size]


def _query_with_retry(api_name: str, request, **kwargs):
    last_exc = None
    for attempt in range(1, API_RETRY_TIMES + 1):
        try:
            return request(**kwargs)
        except Exception as exc:
            last_exc = exc
            if attempt >= API_RETRY_TIMES:
                raise
            print(
                f"Tushare 调用失败: {api_name} | "
                f"第 {attempt}/{API_RETRY_TIMES} 次，准备重试 | {str(exc)[:120]}"
            )
            time.sleep(API_RETRY_DELAY_SECONDS * attempt)
    raise last_exc


def _resolve_stock_basic_frame(limit: int = 0, stock_list: Optional[Iterable[str]] = None) -> pd.DataFrame:
    requested_codes = [str(code).strip() for code in (stock_list or []) if str(code).strip()]
    if requested_codes:
        df = get_tushare_stock_basic(limit=0)
        df = df[df["ts_code"].isin(set(requested_codes))].copy()
    else:
        df = get_tushare_stock_basic(limit=limit)
    df = df.sort_values("ts_code").reset_index(drop=True)
    if requested_codes:
        order_map = {code: idx for idx, code in enumerate(requested_codes)}
        df["_order"] = df["ts_code"].map(order_map).fillna(len(order_map))
        df = df.sort_values(["_order", "ts_code"]).drop(columns=["_order"]).reset_index(drop=True)
        if limit > 0:
            df = df.head(limit).copy()
    return df


def _resolve_stock_list(limit: int = 0, stock_list: Optional[Iterable[str]] = None) -> List[str]:
    df = _resolve_stock_basic_frame(limit=limit, stock_list=stock_list)
    return df["ts_code"].tolist()


def _load_latest_db_enrichment(stock_list: Sequence[str]) -> Tuple[Dict[str, Dict], Dict[str, Dict], Dict[str, Dict]]:
    income_map: Dict[str, Dict] = {}
    balance_map: Dict[str, Dict] = {}
    share_map: Dict[str, Dict] = {}
    if not stock_list:
        return income_map, balance_map, share_map

    with get_conn() as conn:
        for batch in _batched(list(stock_list)):
            placeholders = ", ".join(["%s"] * len(batch))

            financial_sql = (
                "SELECT code, report_type, fields_json FROM financial_report "
                f"WHERE code IN ({placeholders}) "
                "ORDER BY code, report_type, report_date DESC, announce_date DESC"
            )
            with conn.cursor() as cur:
                cur.execute(financial_sql, list(batch))
                for code, report_type, fields_json in cur.fetchall():
                    payload = _loads_json(fields_json)
                    if report_type == "income" and code not in income_map:
                        income_map[code] = payload
                    elif report_type == "balancesheet" and code not in balance_map:
                        balance_map[code] = payload

            share_sql = (
                "SELECT code, fields_json FROM share_structure "
                f"WHERE code IN ({placeholders}) ORDER BY code, query_date DESC"
            )
            with conn.cursor() as cur:
                cur.execute(share_sql, list(batch))
                for code, fields_json in cur.fetchall():
                    if code in share_map:
                        continue
                    share_map[code] = _loads_json(fields_json)

    return income_map, balance_map, share_map


def get_tushare_stock_basic(limit: int = 0) -> pd.DataFrame:
    pro = get_tushare_pro()
    df = _query_with_retry(
        "stock_basic",
        pro.stock_basic,
        exchange="",
        list_status="L",
        fields="ts_code,symbol,name,area,industry,market,list_date",
    )
    df = df.sort_values("ts_code").reset_index(drop=True)
    if limit > 0:
        df = df.head(limit).copy()
    return df


def get_tushare_stock_list(limit: int = 0) -> List[str]:
    df = get_tushare_stock_basic(limit=limit)
    return df["ts_code"].tolist()


def _get_trade_dates(start_date: str, end_date: str) -> List[str]:
    pro = get_tushare_pro()
    cal = _query_with_retry(
        "trade_cal",
        pro.trade_cal,
        exchange="SSE",
        start_date=start_date,
        end_date=end_date or datetime.now().strftime("%Y%m%d"),
        fields="cal_date,is_open",
    )
    cal = cal[cal["is_open"] == 1].sort_values("cal_date")
    return cal["cal_date"].tolist()


def _build_kline_records(frame: pd.DataFrame) -> List[Dict]:
    if frame is None or frame.empty:
        return []
    ordered = frame.sort_values(["ts_code", "trade_date"])
    records = []
    for _, row in ordered.iterrows():
        records.append({
            "code": row["ts_code"],
            "trade_date": _normalize_date(row["trade_date"]),
            "open": _to_float(row.get("open")),
            "high": _to_float(row.get("high")),
            "low": _to_float(row.get("low")),
            "close": _to_float(row.get("close")),
            "volume": int(round(_to_float(row.get("vol")) * 100)),
            "amount": round(_to_float(row.get("amount")) * 1000, 2),
            "pre_close": _to_float(row.get("pre_close")),
        })
    return [record for record in records if record["trade_date"]]


def sync_tushare_daily_kline(start_date: str, end_date: str, limit: int = 0) -> Tuple[int, int]:
    pro = get_tushare_pro()
    stock_list = get_tushare_stock_list(limit=limit)
    allowed_codes = set(stock_list) if limit > 0 else None
    trade_dates = _get_trade_dates(start_date, end_date)
    total_saved = 0

    print(f"开始通过 Tushare 同步日 K 线: {len(trade_dates)} 个交易日")
    for idx, trade_date in enumerate(trade_dates, start=1):
        frame = _query_with_retry("daily", pro.daily, trade_date=trade_date)
        if allowed_codes is not None:
            frame = frame[frame["ts_code"].isin(allowed_codes)].copy()
        records = _build_kline_records(frame)
        save_daily_klines(records)
        total_saved += len(records)
        if idx % 20 == 0 or idx == len(trade_dates):
            print(f"  日线进度: {idx}/{len(trade_dates)} | 累计写入 {total_saved}")
        time.sleep(DAILY_SLEEP_SECONDS)

    return len(stock_list) if limit > 0 else len(get_tushare_stock_list(limit=0)), total_saved


def _pick_latest_row(frame: pd.DataFrame) -> Dict:
    if frame is None or frame.empty:
        return {}
    temp = frame.copy()
    sort_cols = [col for col in ["ann_date", "end_date"] if col in temp.columns]
    if sort_cols:
        temp = temp.sort_values(sort_cols, ascending=False)
    return temp.iloc[0].to_dict()


def _build_basic_snapshot_record(stock_row: Dict, income_row: Dict, balance_row: Dict, snapshot_date: str) -> Dict:
    name = str(stock_row.get("name", "") or "")
    is_st = 1 if ("ST" in name.upper() or "*" in name or "退" in name) else 0
    total_share = _to_float(balance_row.get("total_share"))
    total_assets = _to_float(balance_row.get("total_assets"))
    total_equity = _to_float(balance_row.get("total_hldr_eqy_exc_min_int"))
    net_profit = _to_float(income_row.get("n_income_attr_p"))
    payload = {
        "stock_basic": _json_ready(stock_row),
        "latest_income": _json_ready(income_row),
        "latest_balancesheet": _json_ready(balance_row),
    }
    return {
        "snapshot_date": snapshot_date,
        "code": stock_row["ts_code"],
        "name": name,
        "listing_date": _normalize_date(stock_row.get("list_date")),
        "is_st": is_st,
        "total_shares": total_share,
        "float_shares": 0.0,
        "roe": net_profit / total_equity if total_equity > 0 else 0.0,
        "roa": net_profit / total_assets if total_assets > 0 else 0.0,
        "fields_json": json.dumps(payload, ensure_ascii=False),
    }


def sync_tushare_stock_basics(
    start_date: str,
    end_date: str,
    limit: int = 0,
    stock_list: Optional[Iterable[str]] = None,
    enrich_from_db: bool = True,
) -> Tuple[int, int]:
    pro = get_tushare_pro()
    basic_df = _resolve_stock_basic_frame(limit=limit, stock_list=stock_list)
    stock_rows = basic_df.to_dict("records")
    snapshot_date = datetime.now().strftime("%Y-%m-%d")
    total_saved = 0
    buffer: List[Dict] = []

    deep_enrich = len(stock_rows) <= 300
    db_income_map: Dict[str, Dict] = {}
    db_balance_map: Dict[str, Dict] = {}
    db_share_map: Dict[str, Dict] = {}
    if not deep_enrich:
        print("股票数量较大，基础快照先写入静态字段；ROE/ROA/总股本建议配合 financial/limit 分批补齐")
        if enrich_from_db:
            stock_codes = [row["ts_code"] for row in stock_rows]
            db_income_map, db_balance_map, db_share_map = _load_latest_db_enrichment(stock_codes)
            print(
                f"  使用已落库财务回填：income={len(db_income_map)} | "
                f"balance={len(db_balance_map)} | share={len(db_share_map)}"
            )

    print(f"开始通过 Tushare 同步基础快照: {len(stock_rows)} 只")
    for idx, stock_row in enumerate(stock_rows, start=1):
        income_row = {}
        balance_row = {}
        if deep_enrich:
            income = _query_with_retry(
                "income",
                pro.income,
                ts_code=stock_row["ts_code"],
                start_date=start_date,
                end_date=end_date,
                fields="ts_code,ann_date,end_date,n_income_attr_p,report_type",
            )
            time.sleep(FINANCIAL_SLEEP_SECONDS)
            balance = _query_with_retry(
                "balancesheet",
                pro.balancesheet,
                ts_code=stock_row["ts_code"],
                start_date=start_date,
                end_date=end_date,
                fields="ts_code,ann_date,end_date,total_share,total_assets,total_hldr_eqy_exc_min_int,report_type",
            )
            time.sleep(FINANCIAL_SLEEP_SECONDS)
            income_row = _pick_latest_row(income)
            balance_row = _pick_latest_row(balance)
        elif enrich_from_db:
            code = stock_row["ts_code"]
            income_row = db_income_map.get(code, {})
            balance_row = db_balance_map.get(code, {})
            if (not balance_row.get("total_share")) and code in db_share_map:
                balance_row = {**balance_row, **db_share_map[code]}

        buffer.append(_build_basic_snapshot_record(stock_row, income_row, balance_row, snapshot_date))
        if len(buffer) >= 100:
            save_stock_basic_snapshots(buffer)
            total_saved += len(buffer)
            buffer = []
        if idx % 100 == 0 or idx == len(stock_rows):
            print(f"  基础快照进度: {idx}/{len(stock_rows)} | 已写入 {total_saved + len(buffer)}")

    if buffer:
        save_stock_basic_snapshots(buffer)
        total_saved += len(buffer)
    return len(stock_rows), total_saved


def _statement_to_records(code: str, statement_type: str, frame: pd.DataFrame) -> List[Dict]:
    if frame is None or frame.empty:
        return []
    records = []
    for _, row in frame.iterrows():
        payload = _json_ready(row.to_dict())
        report_date = _normalize_date(payload.get("end_date"))
        announce_date = _normalize_date(payload.get("ann_date"))
        if not report_date:
            continue
        records.append({
            "code": code,
            "report_date": report_date,
            "announce_date": announce_date,
            "report_type": statement_type,
            "fields_json": json.dumps(payload, ensure_ascii=False),
        })
    return records


def _balancesheet_to_share_records(code: str, frame: pd.DataFrame) -> List[Dict]:
    if frame is None or frame.empty:
        return []
    records = []
    for _, row in frame.iterrows():
        payload = _json_ready(row.to_dict())
        query_date = _normalize_date(payload.get("end_date"))
        if not query_date:
            continue
        records.append({
            "code": code,
            "query_date": query_date,
            "fields_json": json.dumps(payload, ensure_ascii=False),
        })
    return records


def sync_tushare_financial_reports(
    start_date: str,
    end_date: str,
    limit: int = 0,
    include_share: bool = True,
    stock_list: Optional[Iterable[str]] = None,
) -> Tuple[int, int, int]:
    pro = get_tushare_pro()
    resolved_stock_list = _resolve_stock_list(limit=limit, stock_list=stock_list)
    total_financial = 0
    total_share = 0

    print(f"开始通过 Tushare 同步财务报表: {len(resolved_stock_list)} 只")
    for idx, code in enumerate(resolved_stock_list, start=1):
        income = _query_with_retry("income", pro.income, ts_code=code, start_date=start_date, end_date=end_date)
        time.sleep(FINANCIAL_SLEEP_SECONDS)
        balance = _query_with_retry("balancesheet", pro.balancesheet, ts_code=code, start_date=start_date, end_date=end_date)
        time.sleep(FINANCIAL_SLEEP_SECONDS)
        cashflow = _query_with_retry("cashflow", pro.cashflow, ts_code=code, start_date=start_date, end_date=end_date)
        time.sleep(FINANCIAL_SLEEP_SECONDS)

        financial_records = []
        financial_records.extend(_statement_to_records(code, "income", income))
        financial_records.extend(_statement_to_records(code, "balancesheet", balance))
        financial_records.extend(_statement_to_records(code, "cashflow", cashflow))
        save_financial_reports(financial_records)
        total_financial += len(financial_records)

        if include_share:
            share_records = _balancesheet_to_share_records(code, balance)
            save_share_structures(share_records)
            total_share += len(share_records)

        if idx % 20 == 0 or idx == len(resolved_stock_list):
            print(
                f"  财务进度: {idx}/{len(resolved_stock_list)} | "
                f"报表 {total_financial} | 股本 {total_share}"
            )

    return len(resolved_stock_list), total_financial, total_share


def sync_tushare_share_structure(
    start_date: str,
    end_date: str,
    limit: int = 0,
    stock_list: Optional[Iterable[str]] = None,
) -> Tuple[int, int]:
    pro = get_tushare_pro()
    resolved_stock_list = _resolve_stock_list(limit=limit, stock_list=stock_list)
    total_share = 0

    print(f"开始通过 Tushare 同步股本结构: {len(resolved_stock_list)} 只")
    for idx, code in enumerate(resolved_stock_list, start=1):
        balance = _query_with_retry("balancesheet", pro.balancesheet, ts_code=code, start_date=start_date, end_date=end_date)
        time.sleep(FINANCIAL_SLEEP_SECONDS)
        share_records = _balancesheet_to_share_records(code, balance)
        save_share_structures(share_records)
        total_share += len(share_records)
        if idx % 50 == 0 or idx == len(resolved_stock_list):
            print(f"  股本进度: {idx}/{len(resolved_stock_list)} | 已写入 {total_share}")

    return len(resolved_stock_list), total_share


def sync_tushare_data(target: str = "all", start_date: str = "20200101", end_date: str = "", limit: int = 0) -> Dict[str, int]:
    ensure_market_sync_tables()
    if not has_tushare_token():
        status = get_tushare_status()
        raise RuntimeError(
            "未检测到 Tushare Token。"
            f" 请设置 TUSHARE_TOKEN 或写入 {status['token_file']}"
        )

    normalized = (target or "all").lower()
    summary = {"stocks": 0, "kline": 0, "basic": 0, "financial": 0, "share": 0}

    if normalized in ("all", "kline"):
        stock_count, kline_count = sync_tushare_daily_kline(start_date, end_date, limit=limit)
        summary["stocks"] = max(summary["stocks"], stock_count)
        summary["kline"] = kline_count
    if normalized in ("all", "basic"):
        stock_count, basic_count = sync_tushare_stock_basics(start_date, end_date, limit=limit)
        summary["stocks"] = max(summary["stocks"], stock_count)
        summary["basic"] = basic_count
    if normalized in ("all", "financial"):
        stock_count, financial_count, share_count = sync_tushare_financial_reports(start_date, end_date, limit=limit, include_share=False)
        summary["stocks"] = max(summary["stocks"], stock_count)
        summary["financial"] = financial_count
        summary["share"] = max(summary["share"], share_count)
    if normalized in ("all", "share"):
        stock_count, share_count = sync_tushare_share_structure(start_date, end_date, limit=limit)
        summary["stocks"] = max(summary["stocks"], stock_count)
        summary["share"] = share_count

    return summary