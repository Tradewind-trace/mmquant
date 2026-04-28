# Eureka Quant

面向 A 股机器学习研究的量化项目，当前只保留三条主线：数据补库、因子研究、机器学习回测。

## 当前主线

- `sync`：通过 Tushare 将股票列表、日线、财务和股本数据补到 MySQL
- `research`：基于 MySQL 行情和基础面做因子计算与评估
- `ml_bar`：基于滚动训练的周频截面机器学习回测策略

## 项目结构

```text
├── run.py                    # 统一入口：backtest / research / sync
├── backtest/
│   ├── engine.py             # 回测调度层
│   ├── matching.py           # 撮合逻辑：T+1、涨跌停、历史ADV约束、停牌处理
│   ├── costs.py              # 费用模型：佣金、印花税、过户费
│   ├── metrics.py            # 指标统计：收益、风险、超额、交易统计
│   ├── reporting.py          # HTML 报告输出
│   └── reports/              # 回测报告目录
├── core/
│   └── models.py             # BacktestStrategy / TradeSignal 等核心协议
├── data/
│   ├── db.py                 # MySQL 读写与建表检查
│   ├── market_data.py        # 统一市场数据读取层
│   ├── sync.py               # 补库统一入口
│   ├── tushare_client.py     # Tushare Token / client 管理
│   └── tushare_sync.py       # Tushare -> MySQL 的实际补库实现
├── factors/
│   ├── base.py               # 因子定义与批量计算引擎
│   ├── evaluator.py          # IC/IR/分组回测评估
│   ├── data_converter.py     # QLib 数据转换
│   └── research.py           # 因子研究主流程
├── strategy/
│   └── ml_bar.py             # 机器学习滚动训练回测策略
├── init_db.sql               # MySQL 初始化脚本
└── ml_artifacts/             # 机器学习样本与调仓预览输出
```

## 架构说明

```text
Tushare API
    |
    v
data/tushare_sync.py
    |
    v
MySQL (daily_kline / stock_basic_snapshot / financial_report / share_structure)
    |
    +--> data/market_data.py --> strategy/ml_bar.py --> backtest/engine.py
    |                                               |
    |                                               +--> matching / costs / metrics / reporting
    |
    +--> data/market_data.py --> factors/research.py
```

核心原则：MySQL 是系统事实源，Tushare 只负责补库，策略与研究统一从 MySQL 读取。

## 环境要求

- Python 3.12
- MySQL 8.0+
- Tushare Token
- pandas / numpy / scikit-learn / xgboost / pymysql / scipy

安装依赖示例：

```bash
pip install pandas numpy scikit-learn xgboost pymysql scipy tushare pyqlib
```

## 快速开始

1. 初始化数据库

```bash
mysql -u root -p < init_db.sql
```

2. 配置 Tushare Token

- 在项目根目录放置 `.tushare_token`
- 或设置环境变量 `TUSHARE_TOKEN`

3. 补库

```bash
python run.py sync all 20230101 20251231 0 tushare
```

4. 运行机器学习回测

```bash
python run.py backtest mlbar 20250701 20251231 200000 20
```

5. 运行因子研究

```bash
python run.py research --start 20230101 --pool all --horizon 5
```

## 命令入口

```bash
python run.py backtest [mlbar|breakout] [start] [end] [cash] ...
python run.py research [--start 20230101] [--pool all|csi300|csi500] [--horizon 5]
python run.py sync [all|kline|basic|financial|share] [start] [end] [limit] [tushare]
```

## 模块说明

### `data/`

- `data/sync.py`：对外的补库入口，只保留 Tushare 主线
- `data/tushare_sync.py`：分目标补库的具体实现
- `data/market_data.py`：股票池、基准、K 线和基础面统一读取
- `data/db.py`：MySQL 连接与表级写入

### `strategy/`

- `strategy/ml_bar.py`：当前机器学习策略主文件
- 负责滚动训练、特征装配、标签构造和周频调仓目标生成

### `factors/`

- `factors/base.py`：默认因子集合与计算引擎
- `factors/research.py`：研究流水线入口
- `factors/evaluator.py`：IC、分层收益、衰减分析与报告生成

### `backtest/`

- `backtest/engine.py`：回测调度层，负责串联策略、撮合、指标和报告
- `backtest/matching.py`：撮合层，已改为历史 ADV 成交量约束，并处理 ST / pre_close / 停牌场景
- `backtest/costs.py`：费用模型层，统一管理佣金、印花税、过户费
- `backtest/metrics.py`：指标统计层，按日期对齐基准后计算 Alpha / Beta / 超额等指标
- `backtest/reporting.py`：报告输出层，生成 HTML 回测报告并展示完整每日持仓

## 推荐工作流

1. 先用 `sync` 补齐股票列表、日线和财务数据
2. 用 `research` 评估候选因子，确认截面有效性
3. 在 `strategy/ml_bar.py` 中迭代特征、标签和训练窗口
4. 用 `backtest mlbar` 验证策略表现
5. 查看 `ml_artifacts/` 和 `backtest/reports/` 输出，决定下一轮迭代

## 当前已知约束

- 当前中证 500 股票池是基于可用基础面和市值的近似构造，不是官方成分股
- 因子和策略都依赖 MySQL 中已有历史数据，补库不完整会直接影响研究结论
- Windows 终端环境下应避免在运行日志中使用 emoji，以免触发编码问题
- 当前滑点已改为基于历史流动性参与率的动态滑点，但仍是日线级近似，不等于盘口级真实成交

## 常见问题

### 如何更新机器学习所需数据？

```bash
python run.py sync all 20230101 20251231 0 tushare
```

### 因子研究需要通达信运行吗？

不需要。当前项目已经移除通达信主线，研究和回测都依赖 Tushare 补库后的 MySQL 数据。

### 回测报告输出到哪里？

输出到 `backtest/reports/`。

### 机器学习中间产物输出到哪里？

输出到 `ml_artifacts/`。
