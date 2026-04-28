# -*- coding: utf-8 -*-
"""回测模块（调度层）。"""

from __future__ import annotations

import os
import time

import pandas as pd

from backtest.costs import FeeModel
from backtest.matching import MAX_VOLUME_PCT, MatchingConfig, execute_pending_orders
from backtest.metrics import calculate_backtest_result
from backtest.reporting import generate_html_report
from core.models import BacktestStrategy, TradeSignal
from data.market_data import get_fundamental_snapshot, load_benchmark_series, load_stock_frames


class Backtest:
  """通用组合级回测引擎。

  当前仅保留调度职责：
  - 策略数据加载
  - 执行上下文准备
  - 调用撮合层
  - 调用指标统计层
  - 调用报告输出层
  """

  def __init__(
    self,
    initial_cash: float = 100000.0,
    commission: float = 0.0003,
    slippage: float = 0.001,
    benchmark_code: str = "000300.SH",
    max_volume_pct: float = MAX_VOLUME_PCT,
    adv_window: int = 20,
    fee_model: FeeModel | None = None,
  ):
    self.initial_cash = initial_cash
    self.commission = commission
    self.slippage = slippage
    self.benchmark_code = benchmark_code
    self.max_volume_pct = max_volume_pct
    self.adv_window = adv_window
    self.fee_model = fee_model or FeeModel(commission_rate=commission)
    self.matching_config = MatchingConfig(
      slippage=slippage,
      max_volume_pct=max_volume_pct,
      adv_window=adv_window,
    )

  def run(self, strategy: BacktestStrategy, start_time: str, end_time: str):
    print("策略数据加载中...")
    stock_data, trading_days = strategy.load_data(start_time, end_time)
    if not stock_data or trading_days is None or len(trading_days) == 0:
      print("策略数据加载失败")
      return None

    stock_data = self._prepare_execution_data(stock_data, start_time, end_time)
    security_meta = get_fundamental_snapshot(list(stock_data.keys()))

    print(f"加载基准 {self.benchmark_code}...")
    bench_series = self._load_benchmark(start_time, end_time)

    cash = self.initial_cash
    positions = {}
    pending_orders = []
    trade_log = []
    equity_records = []
    daily_positions_log = []
    rejected_log = []

    name = strategy.__class__.__name__
    print(f"\n==== 回测开始 [{name}] ====")
    print(f"基准：{self.benchmark_code} | 周期：{start_time} ~ {end_time}")
    print(f"初始资金：{self.initial_cash:,.0f} | 交易日：{len(trading_days)} | 股票池：{len(stock_data)}")
    print(f"规则：T+1 | 涨跌停检查 | 历史ADV成交量限制({self.max_volume_pct:.0%}) | 完整手续费")
    print("===============================\n")

    for day_idx, date in enumerate(trading_days):
      date_str = date.strftime("%Y-%m-%d") if hasattr(date, "strftime") else str(date)[:10]

      for code, pos in positions.items():
        pos["days_held"] += 1
        if code in stock_data and date in stock_data[code].index:
          close_value = pd.to_numeric(stock_data[code].at[date, "Close"], errors="coerce")
          if pd.notna(close_value) and float(close_value) > 0:
            pos["last_close"] = float(close_value)

      if pending_orders:
        cash, positions, pending_orders, new_trades, new_rejects = execute_pending_orders(
          date=date,
          date_str=date_str,
          stock_data=stock_data,
          positions=positions,
          pending_orders=pending_orders,
          cash=cash,
          fee_model=self.fee_model,
          matching_config=self.matching_config,
          security_meta=security_meta,
        )
        trade_log.extend(new_trades)
        rejected_log.extend(new_rejects)

      market_value = sum(pos["amount"] * pos["last_close"] for pos in positions.values())
      portfolio = {
        "cash": cash,
        "positions": {
          code: {
            "amount": pos["amount"],
            "entry_price": pos["entry_price"],
            "entry_date": pos["entry_date"],
            "days_held": pos["days_held"],
            "sellable": pos["amount"] if pos.get("buy_date") != date_str else 0,
          }
          for code, pos in positions.items()
        },
        "total_equity": cash + market_value,
      }

      signals = strategy.on_bar(day_idx, trading_days, stock_data, portfolio)
      if signals:
        for signal in signals:
          if signal.action in {"buy", "sell"}:
            pending_orders.append(signal)

      market_value = sum(pos["amount"] * pos["last_close"] for pos in positions.values())
      total_equity = cash + market_value
      equity_records.append({
        "date": date_str,
        "equity": round(total_equity, 2),
        "cash": round(cash, 2),
      })

      for code, pos in positions.items():
        daily_positions_log.append({
          "date": date_str,
          "code": code,
          "amount": pos["amount"],
          "close": round(pos["last_close"], 2),
          "market_value": round(pos["amount"] * pos["last_close"], 2),
          "pnl": round((pos["last_close"] - pos["entry_price"]) * pos["amount"], 2),
        })

    result = calculate_backtest_result(
      initial_cash=self.initial_cash,
      equity_records=equity_records,
      trade_log=trade_log,
      daily_positions_log=daily_positions_log,
      bench_series=bench_series,
    )
    self._print_result(result, name)
    self._print_rejections(rejected_log)

    codes_str = ", ".join(list(stock_data.keys())[:5])
    if len(stock_data) > 5:
      codes_str += f" ...共{len(stock_data)}只"
    report_path = os.path.join(
      os.path.dirname(__file__),
      "reports",
      f"backtest_{name}_{time.strftime('%Y%m%d_%H%M%S')}.html",
    )
    generate_html_report(result, report_path, codes_str, self.benchmark_code, start_time, end_time, self.initial_cash)
    print(f"HTML报告：{report_path}")
    return result

  def _prepare_execution_data(self, stock_data, start_time: str, end_time: str):
    missing_pre_close = [
      code
      for code, frame in stock_data.items()
      if "pre_close" not in frame.columns and "PreClose" not in frame.columns
    ]
    if not missing_pre_close:
      return stock_data

    extra_frames = load_stock_frames(missing_pre_close, start_time, end_time, fields=["pre_close"])
    for code in missing_pre_close:
      if code not in stock_data or code not in extra_frames:
        continue
      extra = extra_frames[code]
      if "pre_close" not in extra.columns:
        continue
      merged = stock_data[code].join(extra[["pre_close"]], how="left")
      stock_data[code] = merged.sort_index()
    return stock_data

  def _load_benchmark(self, start_time: str, end_time: str):
    series = load_benchmark_series(self.benchmark_code, start_time, end_time)
    if series.empty:
      print("基准数据加载失败")
      return pd.Series(dtype=float)
    return series

  def _print_result(self, result, name: str = ""):
    tag = f" [{name}]" if name else ""
    total_fees = sum(trade.get("fee", 0) for trade in result.trade_log)
    print(f"\n==== 回测结果{tag} ====")
    print(f"策略收益：{result.total_return:.2%}  |  年化：{result.annual_return:.2%}")
    print(f"基准收益：{result.benchmark_return:.2%}  |  超额：{result.excess_return:.2%}")
    print(f"Alpha：{result.alpha:.3f}  |  Beta：{result.beta:.3f}")
    print(f"夏普：{result.sharpe_ratio:.3f}  |  索提诺：{result.sortino_ratio:.3f}")
    print(f"最大回撤：{result.max_drawdown:.2%}  ({result.max_drawdown_start} ~ {result.max_drawdown_end})")
    print(f"胜率：{result.win_rate:.2%}  |  盈亏比：{result.profit_loss_ratio:.3f}")
    print(f"交易次数：{result.trade_count}  |  盈利：{result.win_count}  |  亏损：{result.loss_count}")
    print(f"总手续费：{total_fees:,.2f}元（佣金+印花税+过户费）")
    print("==========================")

  def _print_rejections(self, rejected_log):
    if not rejected_log:
      return
    print(f"被拒绝订单：{len(rejected_log)} 笔")
    limit_up_count = sum(1 for item in rejected_log if "涨停" in item["reason"])
    limit_down_count = sum(1 for item in rejected_log if "跌停" in item["reason"])
    t1_count = sum(1 for item in rejected_log if "T+1" in item["reason"])
    liquidity_count = sum(1 for item in rejected_log if "流动性" in item["reason"] or "成交量" in item["reason"])
    suspended_count = sum(1 for item in rejected_log if "停牌" in item["reason"] or "无有效开盘价" in item["reason"])
    if limit_up_count:
      print(f"  涨停买不到：{limit_up_count} 笔")
    if limit_down_count:
      print(f"  跌停卖不掉：{limit_down_count} 笔")
    if t1_count:
      print(f"  T+1限制：{t1_count} 笔")
    if liquidity_count:
      print(f"  流动性约束：{liquidity_count} 笔")
    if suspended_count:
      print(f"  停牌或无效开盘价：{suspended_count} 笔")


class SimpleBreakoutBacktest(BacktestStrategy):
  """简单突破策略。"""

  def load_data(self, start_time, end_time):
    code = self.config["code"]
    stock_data = load_stock_frames([code], start_time, end_time, fields=["Open", "High", "Low", "Close", "Volume", "pre_close"])
    frame = stock_data.get(code)
    if frame is None or frame.empty:
      return {}, pd.DatetimeIndex([])
    return {code: frame}, frame.index

  def on_bar(self, day_idx, trading_days, stock_data, portfolio):
    code = self.config["code"]
    date = trading_days[day_idx]
    if code not in stock_data or date not in stock_data[code].index:
      return []

    close = float(stock_data[code].loc[date, "Close"])
    lookback = self.config.get("lookback", 20)
    history = stock_data[code].loc[:date, "Close"].values
    if len(history) < lookback:
      return []

    highest = float(history[-lookback:].max())
    lowest = float(history[-lookback:].min())
    has_position = code in portfolio["positions"]

    if not has_position and close >= highest:
      return [TradeSignal(action="buy", code=code, price=close, reason=f"突破{lookback}日高点:{highest:.3f}")]
    if has_position and close <= lowest:
      pos = portfolio["positions"][code]
      return [
        TradeSignal(
          action="sell",
          code=code,
          price=close,
          amount=pos["amount"],
          reason=f"跌破{lookback}日低点:{lowest:.3f}",
        )
      ]
    return []


if __name__ == "__main__":
  engine = Backtest(initial_cash=100000, commission=0.0003, slippage=0.001)
  strategy = SimpleBreakoutBacktest({"code": "510050.SH", "lookback": 20})
  engine.run(strategy, start_time="20250101", end_time="20250320")
