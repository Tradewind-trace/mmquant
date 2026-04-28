# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

Eureka Quant 是面向 A 股机器学习的量化研究项目，有三条主线：数据补库（Tushare → MySQL）、因子研究、机器学习回测。

**核心原则**：MySQL 是系统事实源，Tushare 只负责补库，策略与研究统一从 MySQL 读取。

## 环境要求

- Python 3.12 / MySQL 8.0+ / Tushare Token
- 依赖：`pandas numpy scikit-learn xgboost pymysql scipy tushare pyqlib`
- `.tushare_token` 文件放项目根目录，或设置环境变量 `TUSHARE_TOKEN`
- 虚拟环境：`.venv` 或 `eurekaquant/`

## 常用命令

```bash
# 初始化数据库
mysql -u root -p < init_db.sql

# 数据补库（Tushare → MySQL）
python run.py sync all 20230101 20251231 0 tushare

# 机器学习回测（中证500 XGBoost 周频调仓）
python run.py backtest mlbar 20250701 20251231 200000 20

# 简单突破回测
python run.py backtest breakout 510050.SH 20250101 20250320

# 因子研究
python run.py research --start 20230101 --pool all --horizon 5
```

## 架构总览

```
Tushare API → data/tushare_sync.py → MySQL (tdx_trading)
                                          |
                                          +→ data/market_data.py → strategy/ml_bar.py → backtest/engine.py
                                          |                                              → matching/costs/metrics/reporting
                                          |
                                          +→ data/market_data.py → factors/research.py
```

## 模块职责

| 模块 | 文件 | 职责 |
|------|------|------|
| **入口** | `run.py` | 统一 CLI 入口：backtest / research / sync |
| **协议** | `core/models.py` | `TradeSignal`、`AccountInfo`、`BacktestResult`、`BacktestStrategy` 基类 |
| **数据层** | `data/db.py` | MySQL 连接与表级写入（短连接、异常降级） |
| | `data/market_data.py` | 统一市场数据读取：股票池、K线、基本面元数据 |
| | `data/sync.py` | 补库统一入口 |
| | `data/tushare_sync.py` | Tushare → MySQL 的具体补库实现 |
| | `data/tushare_client.py` | Tushare Token / client 管理 |
| **因子** | `factors/base.py` | `FactorBase` 基类 + 20个内置量价因子 + `FactorEngine` |
| | `factors/evaluator.py` | IC/IR/分组回测评估 |
| | `factors/research.py` | 因子研究主流程 |
| **策略** | `strategy/ml_bar.py` | 中证500 XGBoost 截面选股（滚动训练、周频调仓） |
| **回测** | `backtest/engine.py` | 回测调度层：串联策略、撮合、指标、报告 |
| | `backtest/matching.py` | 撮合：T+1、涨跌停、历史ADV约束、停牌处理 |
| | `backtest/costs.py` | 费用模型：佣金、印花税、过户费 |
| | `backtest/metrics.py` | 指标：收益、风险、超额、交易统计 |
| | `backtest/reporting.py` | HTML 报告输出 → `backtest/reports/` |

## MySQL 数据库

- 库名：`tdx_trading`（见 `init_db.sql`）
- 核心表：`daily_kline`、`stock_basic_snapshot`、`financial_report`、`share_structure`、`trade_log`、`account_snapshot`
- `data/db.py` 中 `DB_ENABLED = False` 可关闭数据库写入
- DB 异常不会阻塞主流程（`_safe_call` 包装）

## 回测引擎规则

- T+1：当日买入次日才能卖
- 涨跌停：涨停买不到，跌停卖不掉
- 延迟执行：T 日信号 → T+1 开盘成交
- 费用：佣金(万三, 最低5元) + 印花税(卖出万五) + 过户费(万一)
- 流动性约束：单笔买入不超过当日成交量 20%（ADV 限制）

## 策略开发

新策略实现 `BacktestStrategy` 基类即可接入回测引擎：

```python
class MyStrategy(BacktestStrategy):
    def load_data(self, start_time, end_time):
        # 返回 (stock_data: dict[code->DataFrame], trading_days: DatetimeIndex)
        ...

    def on_bar(self, day_idx, trading_days, stock_data, portfolio):
        # 返回 list[TradeSignal]，引擎保证先卖后买
        ...
```

## 因子扩展

新增因子继承 `FactorBase`，实现 `name` 属性和 `compute(df)` 方法：

```python
class MyFactor(FactorBase):
    @property
    def name(self): return "MY_FACTOR"
    def compute(self, df): ...  # df 至少含 Open/High/Low/Close/Volume
```

挂入 `factors/base.py` 的 `get_default_factors()` 即可参与全流程评估。

## 已知约束

- 中证500 股票池是基于可用基础面和市值的近似构造，不是官方成分股
- 因子和策略依赖 MySQL 中已有历史数据，补库不完整会影响研究
- Windows 终端环境下应避免在运行日志中使用 emoji（编码问题）
- 滑点基于历史流动性参与率的动态滑点，是日线级近似

## 输出位置

- 回测报告：`backtest/reports/backtest_*.html`
- 机器学习中间产物：`ml_artifacts/`（月度模型、样本面板、调仓预览）
- 因子研究报告：`factors/reports/`
