# -*- coding: utf-8 -*-
"""
统一入口
用法：
        回测：      python run.py backtest [mlbar|breakout] [start] [end] [cash] ...
  因子研究：  python run.py research [--start 20230101] [--pool csi300] [--horizon 5]
    数据补库：  python run.py sync [all|kline|basic|financial|share] [start] [end] [limit] [tushare]
"""
import sys
import os

# 确保项目根目录在 sys.path 中
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

def cmd_backtest(args):
    """回测"""
    target = args[0] if args else "mlbar"
    from backtest.engine import Backtest

    if target in {"zhaban", "jiaoshigun"}:
        print("旧策略 zhaban/jiaoshigun 已停用，当前回测主线是 mlbar。")
        sys.exit(1)

    if target == "breakout":
        from backtest.engine import SimpleBreakoutBacktest
        code = args[1] if len(args) > 1 else "510050.SH"
        st = args[2] if len(args) > 2 else "20250101"
        et = args[3] if len(args) > 3 else "20250320"
        Backtest(initial_cash=100000).run(
            SimpleBreakoutBacktest({"code": code, "lookback": 20}), st, et)

    elif target == "mlbar":
        offset = 0 if (args and args[0] == "mlbar") else -1
        st = args[1 + offset] if len(args) > 1 + offset else "20250701"
        et = args[2 + offset] if len(args) > 2 + offset else "20251231"
        cash = int(args[3 + offset]) if len(args) > 3 + offset else 200000
        topk = int(args[4 + offset]) if len(args) > 4 + offset else 20
        from strategy.ml_bar import Csi500XGBoostBacktestStrategy
        strategy = Csi500XGBoostBacktestStrategy({"top_k": topk})
        Backtest(initial_cash=cash).run(strategy, st, et)

    else:
        print("用法: python run.py backtest [mlbar|breakout] [start] [end] [cash] ...")
def cmd_research(args):
    """因子研究"""
    from factors.research import main as research_main
    # 把 args 注入 sys.argv 以供 argparse 解析
    sys.argv = ["factors.research"] + list(args)
    research_main()


def cmd_sync(args):
    """历史数据补库。"""
    target = args[0] if args else "all"
    start_date = args[1] if len(args) > 1 else "20200101"
    end_date = args[2] if len(args) > 2 else ""
    limit = int(args[3]) if len(args) > 3 else 0
    source = args[4] if len(args) > 4 else "tushare"

    from data.sync import sync_market_data

    try:
        summary = sync_market_data(target=target, start_date=start_date, end_date=end_date, limit=limit, source=source)
    except Exception as exc:
        print(f"数据补库失败: {exc}")
        sys.exit(1)

    print("数据补库完成")
    print(
        f"  股票数: {summary['stocks']} | 日K: {summary['kline']} | "
        f"基础财务: {summary['basic']} | 专业财务: {summary['financial']} | 股本: {summary['share']}"
    )


COMMANDS = {
    "backtest": cmd_backtest,
    "research": cmd_research,
    "sync": cmd_sync,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print("A股交易系统 — 统一入口")
        print("=" * 40)
        print("用法：python run.py <command> [args...]")
        print()
        print("命令：")
        print("  backtest   回测      [mlbar|breakout] [start] [end] [cash] ...")
        print("  research   因子研究  [--start 20230101] [--pool all|csi300|csi500] [--horizon 5]")
        print("  sync       数据补库  [all|kline|basic|financial|share] [start] [end] [limit] [tushare]")
        sys.exit(0)

    cmd = sys.argv[1]
    COMMANDS[cmd](sys.argv[2:])
