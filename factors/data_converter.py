# -*- coding: utf-8 -*-
"""
市场数据 → QLib 二进制格式转换器

QLib 要求的目录结构：
  qlib_data/
    calendars/
      day.txt          # 交易日历，每行一个日期 (yyyy-mm-dd)
    instruments/
      all.txt           # 股票列表，每行: code  start_date  end_date
    features/
      <code>/
        open.day.bin    # float32 二进制，按 calendar 日期对齐
        close.day.bin
        high.day.bin
        low.day.bin
        volume.day.bin
        ...

用法:
    from factors.data_converter import TdxToQlibConverter
    converter = TdxToQlibConverter(output_dir="factors/qlib_data")
    converter.run(start="20200101", end="20260101")
"""
import os
import sys
import struct
import numpy as np
import pandas as pd
from datetime import datetime
from pathlib import Path
from typing import List, Optional

# 项目根目录
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


class TdxToQlibConverter:
    """市场日线 → QLib bin 格式的转换器。保留旧类名兼容历史调用。"""

    # 需要导出的字段（小写 → 通达信字段名）
    FIELDS = ["Open", "High", "Low", "Close", "Volume", "Amount"]

    def __init__(self, output_dir: str = "factors/qlib_data"):
        if os.path.isabs(output_dir):
            self.output_dir = Path(output_dir)
        else:
            self.output_dir = Path(_ROOT) / output_dir
        self._calendar: List[str] = []

    # ------------------------------------------------------------------
    # 公开入口
    # ------------------------------------------------------------------
    def run(self,
            start: str = "20200101",
            end: str = "",
            stock_list: Optional[List[str]] = None,
            period: str = "1d",
            dividend_type: str = "front"):
        """
        一键转换。

        Args:
            start: 起始日期 YYYYMMDD
            end: 截止日期 YYYYMMDD（默认今天）
            stock_list: 股票列表（默认取 A 股全市场）
            period: K线周期（默认日线）
            dividend_type: 复权类型 front/back/none
        """
        from data.market_data import get_all_a_stocks, load_kline_panel

        if not end:
            end = datetime.now().strftime("%Y%m%d")

        # 1) 获取股票列表
        if stock_list is None:
            print("正在获取 A 股全市场股票列表...")
            stock_list = get_all_a_stocks()
        print(f"共 {len(stock_list)} 只股票")

        # 2) 批量拉取 K线数据
        print(f"正在拉取 K线数据 ({start} ~ {end})...")
        kline_data = load_kline_panel(stock_list, start, end, fields=self.FIELDS)
        if not kline_data:
            print("未获取到任何 K线数据")
            return

        # 3) 构建日历
        sample_field = next(iter(kline_data.values()))
        self._calendar = [d.strftime("%Y-%m-%d") for d in sample_field.index]
        print(f"交易日历：{self._calendar[0]} ~ {self._calendar[-1]}，共 {len(self._calendar)} 天")

        # 4) 创建目录结构
        self._prepare_dirs()

        # 5) 写日历
        self._write_calendar()

        # 6) 写 instruments
        self._write_instruments(kline_data, stock_list)

        # 7) 写特征 bin 文件
        self._write_features(kline_data, stock_list)

        print(f"\nQLib 数据已生成: {self.output_dir}")

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------
    @staticmethod
    def _get_a_share_list() -> List[str]:
        """获取沪深 A 股列表（排除 B股、指数、基金等）"""
        from data.market_data import get_all_a_stocks
        return get_all_a_stocks()

    def _prepare_dirs(self):
        for sub in ["calendars", "instruments", "features"]:
            (self.output_dir / sub).mkdir(parents=True, exist_ok=True)

    def _write_calendar(self):
        path = self.output_dir / "calendars" / "day.txt"
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(self._calendar))
        print(f"  日历已写入: {path}")

    def _write_instruments(self, kline_data: dict, stock_list: List[str]):
        """写入 instruments/all.txt（每行: code  start_date  end_date）"""
        sample_df = next(iter(kline_data.values()))
        path = self.output_dir / "instruments" / "all.txt"
        lines = []
        for code in stock_list:
            if code not in sample_df.columns:
                continue
            col = sample_df[code]
            valid = col.dropna()
            if valid.empty:
                continue
            s = valid.index[0].strftime("%Y-%m-%d")
            e = valid.index[-1].strftime("%Y-%m-%d")
            # QLib 用不带后缀的小写代码
            qlib_code = self._to_qlib_code(code)
            lines.append(f"{qlib_code}\t{s}\t{e}")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        print(f"  instruments 已写入: {path} ({len(lines)} 只股票)")

    def _write_features(self, kline_data: dict, stock_list: List[str]):
        """为每只股票写入 feature bin 文件"""
        written = 0
        for code in stock_list:
            qlib_code = self._to_qlib_code(code)
            code_dir = self.output_dir / "features" / qlib_code
            code_dir.mkdir(parents=True, exist_ok=True)

            has_data = False
            for field in self.FIELDS:
                if field not in kline_data:
                    continue
                df = kline_data[field]
                if code not in df.columns:
                    continue
                arr = df[code].values.astype(np.float32)
                bin_path = code_dir / f"{field.lower()}.day.bin"
                arr.tofile(str(bin_path))
                has_data = True

            if has_data:
                written += 1

        print(f"  features 已写入: {written} 只股票")

    @staticmethod
    def _to_qlib_code(tdx_code: str) -> str:
        """
        通达信代码 → QLib 代码。
        '600000.SH' → 'sh600000'
        '000001.SZ' → 'sz000001'
        """
        if "." in tdx_code:
            num, market = tdx_code.split(".", 1)
            return f"{market.lower()}{num}"
        return tdx_code.lower()

    @staticmethod
    def _from_qlib_code(qlib_code: str) -> str:
        """QLib 代码 → 通达信代码"""
        if qlib_code[:2] in ("sh", "sz"):
            market = qlib_code[:2].upper()
            num = qlib_code[2:]
            return f"{num}.{market}"
        return qlib_code


# ── CLI ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="市场数据 → QLib 数据转换")
    parser.add_argument("--start", default="20200101", help="起始日期 YYYYMMDD")
    parser.add_argument("--end", default="", help="截止日期 YYYYMMDD")
    parser.add_argument("--output", default="factors/qlib_data", help="输出目录")
    args = parser.parse_args()
    TdxToQlibConverter(output_dir=args.output).run(start=args.start, end=args.end)


MarketToQlibConverter = TdxToQlibConverter
