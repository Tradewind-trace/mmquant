# -*- coding: utf-8 -*-
"""
信号协议模块
定义策略与交易程序之间的通信数据结构
"""

from dataclasses import dataclass, field
from typing import Optional
import time


@dataclass
class TradeSignal:
    """交易信号：策略输出 → 交易程序接收"""
    action: str             # "buy" / "sell" / "hold" / "pause" / "stop"
    code: str = ""          # 证券代码，如 "510050"
    price: float = 0.0      # 建议价格
    amount: int = 0         # 建议数量（股）
    reason: str = ""        # 信号原因（日志用）
    timestamp: float = field(default_factory=time.time)  # 信号生成时间

    @property
    def is_trade(self):
        return self.action in ("buy", "sell")


@dataclass
class AccountInfo:
    """账户信息：交易程序提供给策略"""
    total_asset: float = 0.0       # 总资产
    available_cash: float = 0.0    # 可用资金
    positions: list = field(default_factory=list)  # 持仓列表
    timestamp: float = field(default_factory=time.time)


@dataclass
class BacktestResult:
    """回测结果（完整指标）"""
    # ---- 收益指标 ----
    total_return: float = 0.0           # 策略收益
    annual_return: float = 0.0          # 策略年化收益
    benchmark_return: float = 0.0       # 基准收益
    excess_return: float = 0.0          # 超额收益
    # ---- 风险指标 ----
    alpha: float = 0.0                  # 阿尔法
    beta: float = 0.0                   # 贝塔
    sharpe_ratio: float = 0.0           # 夏普比率
    sortino_ratio: float = 0.0          # 索提诺比率
    information_ratio: float = 0.0      # 信息比率
    max_drawdown: float = 0.0           # 最大回撤
    max_drawdown_start: str = ""        # 最大回撤起始日
    max_drawdown_end: str = ""          # 最大回撤结束日
    strategy_volatility: float = 0.0    # 策略波动率
    benchmark_volatility: float = 0.0   # 基准波动率
    # ---- 交易指标 ----
    win_rate: float = 0.0               # 胜率
    daily_win_rate: float = 0.0         # 日胜率
    trade_count: int = 0                # 交易次数（卖出）
    win_count: int = 0                  # 盈利次数
    loss_count: int = 0                 # 亏损次数
    profit_loss_ratio: float = 0.0      # 盈亏比
    # ---- 超额收益指标 ----
    daily_excess_return: float = 0.0    # 日均超额收益
    excess_max_drawdown: float = 0.0    # 超额收益最大回撤
    excess_sharpe: float = 0.0          # 超额收益夏普比率
    # ---- 明细数据 ----
    trade_log: list = field(default_factory=list)       # 交易记录
    daily_positions: list = field(default_factory=list)  # 每日持仓与收益
    equity_curve: list = field(default_factory=list)     # 策略净值曲线
    benchmark_curve: list = field(default_factory=list)  # 基准净值曲线
    excess_curve: list = field(default_factory=list)     # 超额收益曲线


class BacktestStrategy:
    """回测策略基类 — 所有回测策略实现此接口即可接入通用回测引擎

    策略只需要关心两件事：
      1. load_data(): 我需要哪些数据？
      2. on_bar():    今天该产生什么信号？

    回测引擎负责：组合管理 / 信号执行 / 指标计算 / HTML报告

    stock_data 格式约定:
      dict[code -> DataFrame(index=DatetimeIndex, columns至少含 Open, Close)]

    portfolio 格式约定:
      {"cash": float,
       "positions": {code: {"amount": int, "entry_price": float,
                            "entry_date": str, "days_held": int}},
       "total_equity": float}
    """

    def __init__(self, config=None):
        self.config = config or {}

    def load_data(self, start_time, end_time):
        """加载策略所需数据（由引擎在回测开始前调用一次）

        Returns:
            stock_data:    dict[code -> DataFrame]
            trading_days:  DatetimeIndex
        """
        raise NotImplementedError

    def on_bar(self, day_idx, trading_days, stock_data, portfolio):
        """逐交易日调用，返回当日交易信号列表

        Args:
            day_idx:      当日在 trading_days 中的索引
            trading_days: 完整交易日历
            stock_data:   load_data 返回的数据（只读）
            portfolio:    当前组合快照（引擎维护）
        Returns:
            list[TradeSignal] — 先卖后买由引擎保证
        """
        return []
