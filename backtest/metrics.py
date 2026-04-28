# -*- coding: utf-8 -*-
"""回测指标统计。"""

from __future__ import annotations

from typing import List, Sequence

import numpy as np
import pandas as pd

from core.models import BacktestResult

RISK_FREE_RATE = 0.02


def _build_equity_frame(equity_records: Sequence[dict]) -> pd.DataFrame:
    eq = pd.DataFrame(equity_records)
    if eq.empty:
        return pd.DataFrame(columns=["date", "equity", "cash", "daily_return"])
    eq["date"] = pd.to_datetime(eq["date"])
    eq = eq.sort_values("date").reset_index(drop=True)
    eq["daily_return"] = eq["equity"].pct_change().fillna(0)
    return eq


def _align_benchmark(eq: pd.DataFrame, bench_series: pd.Series, initial_cash: float) -> pd.DataFrame:
    if eq.empty or bench_series is None or bench_series.empty:
        return pd.DataFrame()

    bench = bench_series.dropna().sort_index().copy()
    bench.index = pd.to_datetime(bench.index).normalize()
    bench = bench[~bench.index.duplicated(keep="last")]

    strategy = eq.set_index("date")["equity"]
    aligned = pd.concat([strategy.rename("strategy_equity"), bench.rename("benchmark_close")], axis=1, join="inner").dropna()
    if len(aligned) < 2:
        return pd.DataFrame()

    aligned["strategy_return"] = aligned["strategy_equity"].pct_change().fillna(0)
    aligned["benchmark_return"] = aligned["benchmark_close"].pct_change().fillna(0)
    aligned["benchmark_equity"] = initial_cash * (1 + aligned["benchmark_return"]).cumprod()
    return aligned


def calculate_backtest_result(
    initial_cash: float,
    equity_records: Sequence[dict],
    trade_log: Sequence[dict],
    daily_positions_log: Sequence[dict],
    bench_series: pd.Series,
) -> BacktestResult:
    eq = _build_equity_frame(equity_records)
    if eq.empty:
        return BacktestResult()

    total_return = (eq["equity"].iloc[-1] / initial_cash) - 1
    annual_return = (1 + total_return) ** (252 / max(len(eq), 1)) - 1

    aligned = _align_benchmark(eq, bench_series, initial_cash)
    benchmark_return = 0.0
    benchmark_volatility = 0.0
    alpha = 0.0
    beta = 0.0
    information_ratio = 0.0
    benchmark_curve: List[dict] = []
    excess_curve: List[dict] = []

    if not aligned.empty:
        benchmark_return = (aligned["benchmark_close"].iloc[-1] / aligned["benchmark_close"].iloc[0]) - 1
        benchmark_volatility = float(aligned["benchmark_return"].std() * np.sqrt(252))
        benchmark_curve = [
            {"date": idx.strftime("%Y-%m-%d"), "equity": round(float(nav), 2)}
            for idx, nav in aligned["benchmark_equity"].items()
        ]
        excess_curve = [
            {
                "date": idx.strftime("%Y-%m-%d"),
                "excess": round((strategy / initial_cash - 1) - (bench_nav / initial_cash - 1), 6),
            }
            for idx, strategy, bench_nav in zip(
                aligned.index,
                aligned["strategy_equity"].values,
                aligned["benchmark_equity"].values,
            )
        ]

        rf = RISK_FREE_RATE / 252
        strategy_daily = aligned["strategy_return"]
        benchmark_daily = aligned["benchmark_return"]
        cov = np.cov(strategy_daily.values, benchmark_daily.values)
        if cov.shape == (2, 2) and cov[1, 1] > 0:
            beta = float(cov[0, 1] / cov[1, 1])
        alpha = float((strategy_daily.mean() - rf - beta * (benchmark_daily.mean() - rf)) * 252)

        active = strategy_daily - benchmark_daily
        tracking_error = float(active.std())
        if tracking_error > 0:
            information_ratio = float(active.mean() / tracking_error * np.sqrt(252))

    excess_return = total_return - benchmark_return
    equity_curve = [
        {"date": row["date"].strftime("%Y-%m-%d"), "equity": round(float(row["equity"]), 2)}
        for _, row in eq.iterrows()
    ]

    cummax = eq["equity"].cummax()
    drawdown = (eq["equity"] - cummax) / cummax
    max_drawdown = abs(drawdown.min())
    dd_end = int(drawdown.idxmin())
    dd_start = int(eq["equity"].iloc[: dd_end + 1].idxmax()) if dd_end >= 0 else 0
    max_dd_start = eq["date"].iloc[dd_start].strftime("%Y-%m-%d") if len(eq) else ""
    max_dd_end = eq["date"].iloc[dd_end].strftime("%Y-%m-%d") if len(eq) else ""

    strategy_volatility = float(eq["daily_return"].std() * np.sqrt(252))
    rf = RISK_FREE_RATE / 252
    excess_daily = eq["daily_return"] - rf
    sharpe = float(excess_daily.mean() / excess_daily.std() * np.sqrt(252)) if excess_daily.std() > 0 else 0.0
    downside = excess_daily[excess_daily < 0]
    downside_std = np.sqrt((downside ** 2).mean()) if len(downside) > 0 else 0.0
    sortino = float(excess_daily.mean() / downside_std * np.sqrt(252)) if downside_std > 0 else 0.0

    sells = [trade for trade in trade_log if trade["action"] == "卖"]
    wins = [trade for trade in sells if trade.get("pnl", 0) > 0]
    losses = [trade for trade in sells if trade.get("pnl", 0) <= 0]
    win_count = len(wins)
    loss_count = len(losses)
    win_rate = win_count / max(len(sells), 1)
    avg_win = np.mean([trade["pnl"] for trade in wins]) if wins else 0.0
    avg_loss = abs(np.mean([trade["pnl"] for trade in losses])) if losses else 1.0
    profit_loss_ratio = float(avg_win / max(avg_loss, 0.01))
    daily_win_rate = float((eq["daily_return"] > 0).sum() / max(len(eq), 1))

    daily_excess_return = 0.0
    excess_max_drawdown = 0.0
    excess_sharpe = 0.0
    if excess_curve:
        excess_series = pd.Series([item["excess"] for item in excess_curve])
        excess_daily_return = excess_series.diff().fillna(0)
        daily_excess_return = float(excess_daily_return.mean())
        excess_cummax = excess_series.cummax()
        excess_max_drawdown = float(abs((excess_series - excess_cummax).min()))
        if excess_daily_return.std() > 0:
            excess_sharpe = float(excess_daily_return.mean() / excess_daily_return.std() * np.sqrt(252))

    return BacktestResult(
        total_return=total_return,
        annual_return=annual_return,
        benchmark_return=benchmark_return,
        excess_return=excess_return,
        alpha=alpha,
        beta=beta,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        information_ratio=information_ratio,
        max_drawdown=max_drawdown,
        max_drawdown_start=max_dd_start,
        max_drawdown_end=max_dd_end,
        strategy_volatility=strategy_volatility,
        benchmark_volatility=benchmark_volatility,
        win_rate=win_rate,
        daily_win_rate=daily_win_rate,
        trade_count=len(sells),
        win_count=win_count,
        loss_count=loss_count,
        profit_loss_ratio=profit_loss_ratio,
        daily_excess_return=daily_excess_return,
        excess_max_drawdown=excess_max_drawdown,
        excess_sharpe=excess_sharpe,
        trade_log=list(trade_log),
        daily_positions=list(daily_positions_log),
        equity_curve=equity_curve,
        benchmark_curve=benchmark_curve,
        excess_curve=excess_curve,
    )