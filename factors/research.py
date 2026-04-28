# -*- coding: utf-8 -*-
"""
因子研究入口脚本

功能：
    1. 从 MySQL / Tushare 同步结果读取数据 → 计算因子 → 评估 IC/IR → 生成 HTML 报告
  2. （可选）导出 QLib bin 格式数据

用法:
    # 完整流水线：拉取数据 + 计算因子 + 生成报告
    python -m factors.research --start 20230101

    # 只导出 QLib 数据
    python -m factors.research --convert-only --start 20200101

    # 指定股票池
    python -m factors.research --pool csi300 --start 20230101
"""
import os
import sys
import argparse
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


def _get_stock_pool(pool_name: str) -> list:
    """获取股票池"""
    from data.market_data import get_stock_pool

    try:
        return get_stock_pool(pool_name)
    except Exception:
        print(f"⚠ 股票池 {pool_name} 获取失败，回退到全 A 股")
        return get_stock_pool("all")


def run_pipeline(args):
    """完整因子研究流水线"""
    from data.market_data import load_kline_panel
    from factors.base import FactorEngine, get_default_factors
    from factors.evaluator import FactorEvaluator
    from datetime import datetime

    end = args.end or datetime.now().strftime("%Y%m%d")
    report_dir = os.path.join(_ROOT, "factors", "reports")
    os.makedirs(report_dir, exist_ok=True)

    # ── Step 1: 获取股票池 ──
    print("=" * 60)
    print("Step 1: 获取股票池")
    print("=" * 60)
    stock_list = _get_stock_pool(args.pool)
    print(f"股票池: {args.pool}，共 {len(stock_list)} 只")

    # ── Step 2: 拉取 K线数据 ──
    print("\n" + "=" * 60)
    print(f"Step 2: 拉取日线数据 ({args.start} ~ {end})")
    print("=" * 60)
    t0 = time.time()
    kline_data = load_kline_panel(stock_list, args.start, end)
    if not kline_data:
        print("未获取到 K线数据，请先运行 sync 补库")
        return
    sample = next(iter(kline_data.values()))
    print(f"数据维度: {sample.shape[0]} 天 × {sample.shape[1]} 只股票，耗时 {time.time()-t0:.1f}s")

    # ── Step 3: 计算因子 ──
    print("\n" + "=" * 60)
    print("Step 3: 计算因子")
    print("=" * 60)
    t0 = time.time()
    factors = get_default_factors()
    if args.factors:
        # 过滤指定因子
        names = set(args.factors.split(","))
        factors = [f for f in factors if f.name in names]
    print(f"将计算 {len(factors)} 个因子:")
    for f in factors:
        print(f"  - {f.name}")

    engine = FactorEngine(factors)
    factor_data = engine.compute_all(kline_data)
    print(f"因子计算完成，耗时 {time.time()-t0:.1f}s")

    # ── Step 4: IC / IR 评估 ──
    print("\n" + "=" * 60)
    print(f"Step 4: 因子评估 (horizon={args.horizon}天)")
    print("=" * 60)
    t0 = time.time()
    evaluator = FactorEvaluator(factor_data, kline_data["Close"])
    report = evaluator.full_report(horizon=args.horizon, n_groups=args.groups)

    # 打印汇总表
    summary = evaluator.summary_table(horizon=args.horizon)
    print(f"\n因子评估完成，耗时 {time.time()-t0:.1f}s")
    print("\nIC/IR 排名:")
    print(summary.to_string())

    # ── Step 5: 生成 HTML 报告 ──
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = os.path.join(report_dir, f"factor_report_{timestamp}.html")
    FactorEvaluator.generate_html_report(report, save_path=report_path)

    print("\n" + "=" * 60)
    print("因子研究完成")
    print(f"报告: {report_path}")
    print("=" * 60)


def run_convert(args):
    """仅数据转换"""
    from factors.data_converter import TdxToQlibConverter
    from datetime import datetime
    end = args.end or datetime.now().strftime("%Y%m%d")
    converter = TdxToQlibConverter(output_dir=args.output)
    stock_list = _get_stock_pool(args.pool) if args.pool != "all" else None
    converter.run(start=args.start, end=end, stock_list=stock_list)


def main():
    parser = argparse.ArgumentParser(description="因子研究框架")
    parser.add_argument("--start", default="20230101", help="起始日期 YYYYMMDD")
    parser.add_argument("--end", default="", help="截止日期 YYYYMMDD（默认今天）")
    parser.add_argument("--pool", default="all", choices=["all", "csi300", "csi500"],
                        help="股票池")
    parser.add_argument("--horizon", type=int, default=5, help="收益计算天数")
    parser.add_argument("--groups", type=int, default=5, help="分组数")
    parser.add_argument("--factors", default="", help="指定因子（逗号分隔），空=全部")
    parser.add_argument("--convert-only", action="store_true", help="仅导出 QLib 格式数据")
    parser.add_argument("--output", default="factors/qlib_data", help="QLib 数据输出目录")

    args = parser.parse_args()

    if args.convert_only:
        run_convert(args)
    else:
        run_pipeline(args)


if __name__ == "__main__":
    main()
