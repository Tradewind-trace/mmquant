# -*- coding: utf-8 -*-
"""统一市场数据访问层：优先读 MySQL，同一套接口服务策略、研究和回测。"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Dict, Iterable, List, Optional, Sequence

import pandas as pd

from data.db import get_conn
from data.tushare_client import has_tushare_token, get_tushare_pro


DEFAULT_FIELDS = ("Open", "High", "Low", "Close", "Volume", "Amount")
A_SHARE_PREFIXES = ("00", "30", "60", "68")


def _normalize_date(value) -> Optional[date]:
    if value in (None, "", 0):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _to_timestamp(value) -> pd.Timestamp:
    normalized = _normalize_date(value)
    return pd.Timestamp(normalized) if normalized else pd.NaT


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


def is_a_share_code(code: str) -> bool:
    if not code:
        return False
    pure = code.split(".")[0]
    return pure.startswith(A_SHARE_PREFIXES)


def _load_latest_snapshot_rows(stock_list: Optional[Sequence[str]] = None) -> List[tuple]:
    rows: List[tuple] = []
    with get_conn() as conn:
        if stock_list:
            for batch in _batched(list(stock_list)):
                placeholders = ", ".join(["%s"] * len(batch))
                sql = (
                    "SELECT code, name, listing_date, is_st, total_shares, float_shares, roe, roa, fields_json, snapshot_date "
                    f"FROM stock_basic_snapshot WHERE code IN ({placeholders}) ORDER BY code, snapshot_date DESC"
                )
                with conn.cursor() as cur:
                    cur.execute(sql, list(batch))
                    rows.extend(cur.fetchall())
        else:
            sql = (
                "SELECT code, name, listing_date, is_st, total_shares, float_shares, roe, roa, fields_json, snapshot_date "
                "FROM stock_basic_snapshot ORDER BY code, snapshot_date DESC"
            )
            with conn.cursor() as cur:
                cur.execute(sql)
                rows = list(cur.fetchall())
    return rows


def _load_latest_share_rows(stock_list: Optional[Sequence[str]] = None) -> List[tuple]:
    rows: List[tuple] = []
    with get_conn() as conn:
        if stock_list:
            for batch in _batched(list(stock_list)):
                placeholders = ", ".join(["%s"] * len(batch))
                sql = (
                    "SELECT code, fields_json, query_date FROM share_structure "
                    f"WHERE code IN ({placeholders}) ORDER BY code, query_date DESC"
                )
                with conn.cursor() as cur:
                    cur.execute(sql, list(batch))
                    rows.extend(cur.fetchall())
        else:
            with conn.cursor() as cur:
                cur.execute("SELECT code, fields_json, query_date FROM share_structure ORDER BY code, query_date DESC")
                rows = list(cur.fetchall())
    return rows


def _load_latest_financial_rows(stock_list: Optional[Sequence[str]] = None) -> List[tuple]:
    rows: List[tuple] = []
    with get_conn() as conn:
        if stock_list:
            for batch in _batched(list(stock_list)):
                placeholders = ", ".join(["%s"] * len(batch))
                sql = (
                    "SELECT code, report_type, fields_json, report_date, announce_date "
                    f"FROM financial_report WHERE code IN ({placeholders}) "
                    "ORDER BY code, report_type, report_date DESC, announce_date DESC"
                )
                with conn.cursor() as cur:
                    cur.execute(sql, list(batch))
                    rows.extend(cur.fetchall())
        else:
            sql = (
                "SELECT code, report_type, fields_json, report_date, announce_date "
                "FROM financial_report ORDER BY code, report_type, report_date DESC, announce_date DESC"
            )
            with conn.cursor() as cur:
                cur.execute(sql)
                rows = list(cur.fetchall())
    return rows


def get_security_metadata(stock_list: Optional[Sequence[str]] = None) -> Dict[str, Dict]:
    snapshot_rows = _load_latest_snapshot_rows(stock_list)
    share_rows = _load_latest_share_rows(stock_list)
    financial_rows = _load_latest_financial_rows(stock_list)

    result: Dict[str, Dict] = {}
    for code, name, listing_date, is_st, total_shares, float_shares, roe, roa, fields_json, snapshot_date in snapshot_rows:
        if code in result:
            continue
        payload = _loads_json(fields_json)
        stock_basic = payload.get("stock_basic", payload)
        industry_name = stock_basic.get("industry") or payload.get("industry_name") or "UNKNOWN"
        result[code] = {
            "code": code,
            "name": name or stock_basic.get("name", ""),
            "listing_date": _normalize_date(listing_date) or _normalize_date(stock_basic.get("list_date")),
            "listing_ts": _to_timestamp(listing_date) if listing_date else _to_timestamp(stock_basic.get("list_date")),
            "is_st": bool(is_st),
            "industry_name": str(industry_name or "UNKNOWN"),
            "total_shares": float(total_shares or 0),
            "float_shares": float(float_shares or 0),
            "roe": float(roe or 0),
            "roa": float(roa or 0),
            "snapshot_date": _normalize_date(snapshot_date),
            "fields_json": payload,
        }

    for code, fields_json, _query_date in share_rows:
        if code not in result:
            continue
        if result[code].get("total_shares"):
            continue
        payload = _loads_json(fields_json)
        result[code]["total_shares"] = float(payload.get("total_share") or 0)

    seen_financial = set()
    for code, report_type, fields_json, _report_date, _announce_date in financial_rows:
        key = (code, report_type)
        if key in seen_financial:
            continue
        seen_financial.add(key)
        if code not in result:
            result[code] = {
                "code": code,
                "name": "",
                "listing_date": None,
                "listing_ts": pd.NaT,
                "is_st": False,
                "industry_name": "UNKNOWN",
                "total_shares": 0.0,
                "float_shares": 0.0,
                "roe": 0.0,
                "roa": 0.0,
                "snapshot_date": None,
                "fields_json": {},
            }
        payload = _loads_json(fields_json)
        result[code].setdefault("financial", {})[report_type] = payload

    for info in result.values():
        income = info.get("financial", {}).get("income", {})
        balance = info.get("financial", {}).get("balancesheet", {})
        net_profit = float(income.get("n_income_attr_p") or 0)
        total_assets = float(balance.get("total_assets") or 0)
        total_equity = float(balance.get("total_hldr_eqy_exc_min_int") or 0)
        total_share = float(balance.get("total_share") or 0)
        if not info.get("total_shares") and total_share > 0:
            info["total_shares"] = total_share
        if not info.get("roe") and total_equity > 0:
            info["roe"] = net_profit / total_equity
        if not info.get("roa") and total_assets > 0:
            info["roa"] = net_profit / total_assets
    return result


def get_all_a_stocks(limit: int = 0) -> List[str]:
    metadata = get_security_metadata()
    codes = sorted(code for code in metadata if is_a_share_code(code))
    if limit > 0:
        return codes[:limit]
    return codes


def get_industry_map(stock_list: Sequence[str]) -> Dict[str, str]:
    metadata = get_security_metadata(stock_list)
    return {code: info.get("industry_name") or "UNKNOWN" for code, info in metadata.items()}


def get_fundamental_snapshot(stock_list: Sequence[str]) -> Dict[str, Dict]:
    metadata = get_security_metadata(stock_list)
    result = {}
    for code in stock_list:
        if code not in metadata:
            continue
        info = metadata[code]
        result[code] = {
            "roe": float(info.get("roe") or 0),
            "roa": float(info.get("roa") or 0),
            "total_shares": float(info.get("total_shares") or 0),
            "listing_date": int(info["listing_date"].strftime("%Y%m%d")) if info.get("listing_date") else 0,
            "listing_ts": info.get("listing_ts", pd.NaT),
            "is_st": bool(info.get("is_st")),
            "name": info.get("name", ""),
            "industry_name": info.get("industry_name", "UNKNOWN"),
        }
    return result


def _load_latest_close_map(stock_list: Optional[Sequence[str]] = None) -> Dict[str, float]:
    rows = []
    with get_conn() as conn:
        if stock_list:
            for batch in _batched(list(stock_list)):
                placeholders = ", ".join(["%s"] * len(batch))
                sql = (
                    "SELECT code, trade_date, close FROM daily_kline "
                    f"WHERE code IN ({placeholders}) ORDER BY code, trade_date DESC"
                )
                with conn.cursor() as cur:
                    cur.execute(sql, list(batch))
                    rows.extend(cur.fetchall())
        else:
            with conn.cursor() as cur:
                cur.execute("SELECT code, trade_date, close FROM daily_kline ORDER BY code, trade_date DESC")
                rows = list(cur.fetchall())
    close_map: Dict[str, float] = {}
    for code, _trade_date, close in rows:
        if code not in close_map:
            close_map[code] = float(close or 0)
    return close_map


def get_stock_pool(pool_name: str, limit: int = 0) -> List[str]:
    normalized = (pool_name or "all").lower()
    all_codes = get_all_a_stocks(limit=0)
    if normalized == "all":
        return all_codes[:limit] if limit > 0 else all_codes

    metadata = get_security_metadata(all_codes)
    close_map = _load_latest_close_map(all_codes)
    ranked = []
    fallback_ranked = []
    for code in all_codes:
        info = metadata.get(code, {})
        if info.get("is_st"):
            continue
        listing_date = info.get("listing_date")
        if listing_date and (datetime.now().date() - listing_date).days < 120:
            continue
        close = close_map.get(code, 0)
        if close <= 0:
            continue
        total_shares = float(info.get("total_shares") or 0)
        market_cap = close * total_shares
        if market_cap > 0:
            ranked.append((code, market_cap))
        fallback_ranked.append((code, close))

    if len(ranked) >= 300:
        ranked.sort(key=lambda item: item[1], reverse=True)
        codes = [code for code, _ in ranked]
    else:
        fallback_ranked.sort(key=lambda item: item[1], reverse=True)
        codes = [code for code, _ in fallback_ranked]

    if normalized == "csi300":
        codes = codes[:300]
    elif normalized == "csi500":
        codes = codes[300:800] if len(codes) >= 800 else codes[:500]
    else:
        raise ValueError(f"不支持的股票池: {pool_name}")

    if limit > 0:
        return codes[:limit]
    return codes


def load_kline_panel(stock_list: Sequence[str], start_time: str, end_time: str, fields: Sequence[str] = DEFAULT_FIELDS) -> Dict[str, pd.DataFrame]:
    if not stock_list:
        return {}
    start_date = _normalize_date(start_time)
    end_date = _normalize_date(end_time)
    if not start_date or not end_date:
        raise ValueError("start_time/end_time 必须是有效日期")

    rows = []
    db_fields = [field.lower() for field in fields if field.lower() in {"open", "high", "low", "close", "volume", "amount", "pre_close"}]
    columns = ["code", "trade_date"] + db_fields
    with get_conn() as conn:
        for batch in _batched(list(stock_list)):
            placeholders = ", ".join(["%s"] * len(batch))
            sql = (
                f"SELECT {', '.join(columns)} FROM daily_kline "
                f"WHERE code IN ({placeholders}) AND trade_date BETWEEN %s AND %s ORDER BY trade_date, code"
            )
            params = list(batch) + [start_date, end_date]
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows.extend(cur.fetchall())

    if not rows:
        return {}

    frame = pd.DataFrame(rows, columns=columns)
    frame["trade_date"] = pd.to_datetime(frame["trade_date"])
    if db_fields:
        frame[db_fields] = frame[db_fields].apply(pd.to_numeric, errors="coerce")
    panel = {}
    for field in fields:
        db_field = field.lower()
        if db_field not in frame.columns:
            continue
        pivot = frame.pivot(index="trade_date", columns="code", values=db_field).sort_index()
        pivot.columns.name = None
        panel[field] = pivot
    return panel


def load_stock_frames(stock_list: Sequence[str], start_time: str, end_time: str, fields: Sequence[str] = DEFAULT_FIELDS) -> Dict[str, pd.DataFrame]:
    panel = load_kline_panel(stock_list, start_time, end_time, fields=fields)
    if not panel:
        return {}
    codes = sorted({code for df in panel.values() for code in df.columns})
    stock_data: Dict[str, pd.DataFrame] = {}
    for code in codes:
        data = {}
        for field, field_df in panel.items():
            if code in field_df.columns:
                data[field] = field_df[code]
        if data:
            stock_data[code] = pd.DataFrame(data).dropna(how="all")
    return stock_data


def get_recent_trade_dates(count: int, end_time: str = "") -> List[pd.Timestamp]:
    if count <= 0:
        return []
    with get_conn() as conn:
        sql = "SELECT DISTINCT trade_date FROM daily_kline"
        params: List = []
        end_date = _normalize_date(end_time) if end_time else None
        if end_date:
            sql += " WHERE trade_date <= %s"
            params.append(end_date)
        sql += " ORDER BY trade_date DESC LIMIT %s"
        params.append(count)
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    dates = [pd.Timestamp(row[0]) for row in rows]
    return sorted(dates)


def load_recent_stock_frames(stock_list: Sequence[str], count: int, fields: Sequence[str] = DEFAULT_FIELDS, end_time: str = "") -> Dict[str, pd.DataFrame]:
    dates = get_recent_trade_dates(count, end_time=end_time)
    if not dates:
        return {}
    start_time = dates[0].strftime("%Y%m%d")
    end_marker = dates[-1].strftime("%Y%m%d")
    stock_data = load_stock_frames(stock_list, start_time, end_marker, fields=fields)
    trimmed = {}
    for code, df in stock_data.items():
        trimmed_df = df[df.index.isin(dates)].sort_index()
        if not trimmed_df.empty:
            trimmed[code] = trimmed_df.tail(count)
    return trimmed


def load_benchmark_series(code: str, start_time: str, end_time: str) -> pd.Series:
    panel = load_kline_panel([code], start_time, end_time, fields=["Close"])
    close_df = panel.get("Close") if panel else None
    if close_df is None or code not in close_df.columns:
        if not has_tushare_token():
            return pd.Series(dtype=float)
        pro = get_tushare_pro()
        try:
            if code.endswith((".SH", ".SZ")) and code.split(".")[0].startswith(("000", "399")):
                frame = pro.index_daily(ts_code=code, start_date=start_time, end_date=end_time)
            else:
                frame = pro.fund_daily(ts_code=code, start_date=start_time, end_date=end_time)
        except Exception:
            return pd.Series(dtype=float)
        if frame is None or frame.empty or "close" not in frame.columns:
            return pd.Series(dtype=float)
        frame = frame.sort_values("trade_date")
        series = pd.Series(frame["close"].values, index=pd.to_datetime(frame["trade_date"]))
        series.name = code
        return series
    return close_df[code].dropna()