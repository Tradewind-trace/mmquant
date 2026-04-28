# -*- coding: utf-8 -*-
"""回测撮合逻辑。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from core.models import TradeSignal
from backtest.costs import FeeModel, calc_fees

LIMIT_UP_PCT = 0.10
LIMIT_UP_PCT_ST = 0.05
LIMIT_UP_PCT_KC = 0.20
MAX_VOLUME_PCT = 0.20


@dataclass(frozen=True)
class MatchingConfig:
    slippage: float = 0.001
    max_volume_pct: float = MAX_VOLUME_PCT
    adv_window: int = 20


def calc_limit_pct(code: str, is_st: bool = False) -> float:
    pure = code.split(".")[0] if "." in code else code
    if is_st:
        return LIMIT_UP_PCT_ST
    if pure.startswith("68") or pure.startswith("30"):
        return LIMIT_UP_PCT_KC
    return LIMIT_UP_PCT


def is_limit_up(price: float, pre_close: float, code: str, is_st: bool = False) -> bool:
    if pre_close <= 0:
        return False
    limit_price = round(pre_close * (1 + calc_limit_pct(code, is_st=is_st)), 2)
    return price >= limit_price


def is_limit_down(price: float, pre_close: float, code: str, is_st: bool = False) -> bool:
    if pre_close <= 0:
        return False
    limit_price = round(pre_close * (1 - calc_limit_pct(code, is_st=is_st)), 2)
    return price <= limit_price


def _clone_signal(signal: TradeSignal, amount: int) -> TradeSignal:
    return TradeSignal(
        action=signal.action,
        code=signal.code,
        price=signal.price,
        amount=amount,
        reason=signal.reason,
    )


def _floor_lot(amount: float) -> int:
    return max(int(amount // 100) * 100, 0)


def _get_pre_close(frame: pd.DataFrame, date: pd.Timestamp, fallback: float = 0.0) -> float:
    for column in ("pre_close", "PreClose", "preClose"):
        if column in frame.columns and date in frame.index:
            value = pd.to_numeric(frame.at[date, column], errors="coerce")
            if pd.notna(value) and float(value) > 0:
                return float(value)

    if "Close" not in frame.columns:
        return fallback

    history = pd.to_numeric(frame.loc[:date, "Close"], errors="coerce").iloc[:-1].dropna()
    if not history.empty:
        return float(history.iloc[-1])
    return fallback


def _get_adv_capacity(frame: pd.DataFrame, date: pd.Timestamp, max_volume_pct: float, adv_window: int) -> int:
    if max_volume_pct <= 0:
        return 0
    if "Volume" not in frame.columns:
        return 0

    history = pd.to_numeric(frame.loc[:date, "Volume"], errors="coerce").iloc[:-1].dropna()
    if history.empty:
        return 0

    avg_volume = float(history.tail(adv_window).mean())
    return _floor_lot(avg_volume * max_volume_pct)


def _estimate_participation(frame: pd.DataFrame, date: pd.Timestamp, amount: int, adv_window: int) -> float:
    if amount <= 0 or "Volume" not in frame.columns:
        return 0.0
    history = pd.to_numeric(frame.loc[:date, "Volume"], errors="coerce").iloc[:-1].dropna()
    if history.empty:
        return 0.0
    avg_volume = float(history.tail(adv_window).mean())
    if avg_volume <= 0:
        return 0.0
    return min(float(amount) / avg_volume, 1.0)


def _effective_slippage(base_slippage: float, frame: pd.DataFrame, date: pd.Timestamp, amount: int, adv_window: int) -> float:
    """按历史流动性参与率放大滑点，避免固定滑点过于乐观。"""
    participation = _estimate_participation(frame, date, amount, adv_window)
    return base_slippage * (1 + 5 * participation)


def _build_reject(date_str: str, code: str, action: str, reason: str) -> Dict:
    return {"date": date_str, "code": code, "action": action, "reason": reason}


def execute_pending_orders(
    date: pd.Timestamp,
    date_str: str,
    stock_data: Dict[str, pd.DataFrame],
    positions: Dict[str, Dict],
    pending_orders: Sequence[TradeSignal],
    cash: float,
    fee_model: FeeModel,
    matching_config: MatchingConfig,
    security_meta: Optional[Dict[str, Dict]] = None,
) -> Tuple[float, Dict[str, Dict], List[TradeSignal], List[Dict], List[Dict]]:
    """执行待撮合订单。

    真实性改进：
    - 成交量约束改为历史 ADV，而不是使用当日最终成交量
    - 停牌/无有效开盘价的卖单会保留到下一日继续尝试
    - 涨跌停判断可使用 pre_close 和 ST 状态
    """

    security_meta = security_meta or {}
    trade_log: List[Dict] = []
    rejected_log: List[Dict] = []
    next_pending_orders: List[TradeSignal] = []

    sell_orders = [order for order in pending_orders if order.action == "sell"]
    buy_orders = [order for order in pending_orders if order.action == "buy"]

    for signal in sell_orders:
        code = signal.code
        position = positions.get(code)
        if not position:
            continue
        if position.get("buy_date") == date_str:
            rejected_log.append(_build_reject(date_str, code, "卖", "T+1限制：买入当天不可卖出"))
            continue

        frame = stock_data.get(code)
        if frame is None or date not in frame.index:
            rejected_log.append(_build_reject(date_str, code, "卖", "停牌或无行情数据，顺延到下一交易日"))
            next_pending_orders.append(_clone_signal(signal, signal.amount or position["amount"]))
            continue

        today_open = pd.to_numeric(frame.at[date, "Open"], errors="coerce") if "Open" in frame.columns else np.nan
        if pd.isna(today_open) or float(today_open) <= 0:
            rejected_log.append(_build_reject(date_str, code, "卖", "停牌或无有效开盘价，顺延到下一交易日"))
            next_pending_orders.append(_clone_signal(signal, signal.amount or position["amount"]))
            continue

        meta = security_meta.get(code, {})
        pre_close = _get_pre_close(frame, date, fallback=float(position.get("last_close", 0)))
        if is_limit_down(float(today_open), pre_close, code, is_st=bool(meta.get("is_st"))):
            rejected_log.append(_build_reject(date_str, code, "卖", f"跌停封板无法卖出 open={float(today_open):.2f}"))
            next_pending_orders.append(_clone_signal(signal, signal.amount or position["amount"]))
            continue

        requested_amount = signal.amount if signal.amount > 0 else position["amount"]
        requested_amount = min(requested_amount, position["amount"])
        max_amount = _get_adv_capacity(frame, date, matching_config.max_volume_pct, matching_config.adv_window)
        if max_amount > 0 and requested_amount > max_amount:
            rejected_log.append(_build_reject(date_str, code, "卖", f"流动性约束仅卖出 {max_amount} 股，剩余顺延"))
            next_pending_orders.append(_clone_signal(signal, requested_amount - max_amount))
            requested_amount = max_amount
        if requested_amount < 100:
            rejected_log.append(_build_reject(date_str, code, "卖", "历史成交量不足，无法完成最小卖出手数"))
            next_pending_orders.append(_clone_signal(signal, signal.amount or position["amount"]))
            continue

        sell_slippage = _effective_slippage(matching_config.slippage, frame, date, requested_amount, matching_config.adv_window)
        sell_price = float(today_open) * (1 - sell_slippage)
        fees = calc_fees(sell_price, requested_amount, fee_model, is_sell=True)
        revenue = sell_price * requested_amount - fees["total"]
        pnl = (sell_price - position["entry_price"]) * requested_amount - fees["total"]
        cash += revenue

        trade_log.append({
            "date": date_str,
            "time": "09:30:00",
            "code": code,
            "action": "卖",
            "order_type": "次日开盘价",
            "amount": -requested_amount,
            "price": round(sell_price, 2),
            "turnover": round(-sell_price * requested_amount, 2),
            "fee": fees["total"],
            "pnl": round(pnl, 2),
            "fee_detail": fees,
            "reason": signal.reason,
        })

        position["amount"] -= requested_amount
        if position["amount"] <= 0:
            del positions[code]

    for signal in buy_orders:
        code = signal.code
        if code in positions:
            continue

        frame = stock_data.get(code)
        if frame is None or date not in frame.index:
            rejected_log.append(_build_reject(date_str, code, "买", "停牌或无行情数据，买单取消"))
            continue

        today_open = pd.to_numeric(frame.at[date, "Open"], errors="coerce") if "Open" in frame.columns else np.nan
        today_close = pd.to_numeric(frame.at[date, "Close"], errors="coerce") if "Close" in frame.columns else np.nan
        if pd.isna(today_open) or float(today_open) <= 0:
            rejected_log.append(_build_reject(date_str, code, "买", "停牌或无有效开盘价，买单取消"))
            continue

        meta = security_meta.get(code, {})
        pre_close = _get_pre_close(frame, date)
        if is_limit_up(float(today_open), pre_close, code, is_st=bool(meta.get("is_st"))):
            rejected_log.append(_build_reject(date_str, code, "买", f"涨停封板无法买入 open={float(today_open):.2f}"))
            continue

        amount = signal.amount
        base_buy_price = float(today_open) * (1 + matching_config.slippage)
        if amount <= 0:
            amount = _floor_lot((cash * 0.95) / max(base_buy_price, 0.01))
        if amount < 100:
            continue

        max_amount = _get_adv_capacity(frame, date, matching_config.max_volume_pct, matching_config.adv_window)
        if max_amount < 100:
            rejected_log.append(_build_reject(date_str, code, "买", "历史成交量不足，无法完成最小买入手数"))
            continue
        if amount > max_amount:
            rejected_log.append(_build_reject(date_str, code, "买", f"流动性约束仅买入 {max_amount} 股"))
            amount = max_amount

        buy_slippage = _effective_slippage(matching_config.slippage, frame, date, amount, matching_config.adv_window)
        buy_price = float(today_open) * (1 + buy_slippage)

        fees = calc_fees(buy_price, amount, fee_model, is_sell=False)
        cost = buy_price * amount + fees["total"]
        if cost > cash:
            affordable = _floor_lot((cash - fee_model.min_commission) / max(buy_price * (1 + fee_model.commission_rate + fee_model.transfer_fee_rate), 0.01))
            if affordable < 100:
                continue
            amount = min(amount, affordable)
            fees = calc_fees(buy_price, amount, fee_model, is_sell=False)
            cost = buy_price * amount + fees["total"]
            if cost > cash:
                continue

        cash -= cost
        last_close = float(today_close) if pd.notna(today_close) and float(today_close) > 0 else buy_price
        positions[code] = {
            "amount": amount,
            "entry_price": buy_price,
            "entry_date": date_str,
            "days_held": 0,
            "last_close": last_close,
            "buy_date": date_str,
        }

        trade_log.append({
            "date": date_str,
            "time": "09:30:00",
            "code": code,
            "action": "买",
            "order_type": "次日开盘价",
            "amount": amount,
            "price": round(buy_price, 2),
            "turnover": round(buy_price * amount, 2),
            "fee": fees["total"],
            "fee_detail": fees,
            "reason": signal.reason,
        })

    return cash, positions, next_pending_orders, trade_log, rejected_log