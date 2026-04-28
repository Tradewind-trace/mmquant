# -*- coding: utf-8 -*-
"""
因子评估模块

核心指标：
  - IC (Information Coefficient)：因子值与未来 N 日收益的秩相关
  - IR (Information Ratio)：IC_mean / IC_std
  - 分组回测：按因子值分 N 组，比较各组收益
  - 因子衰减：不同持仓天数的 IC 曲线

用法::

    from factors.evaluator import FactorEvaluator
    evaluator = FactorEvaluator(factor_df, return_df)
    report = evaluator.full_report()
    evaluator.plot_ic(report, save_path="factors/reports/ic.html")
"""
import numpy as np
import pandas as pd
from typing import Dict, Optional, Tuple
from scipy import stats


class FactorEvaluator:
    """
    因子评估器。

    Args:
        factor_data: Dict[factor_name, DataFrame(index=dates, columns=codes)]
        price_df: Close 价格的 DataFrame(index=dates, columns=codes)
    """

    def __init__(self,
                 factor_data: Dict[str, pd.DataFrame],
                 price_df: pd.DataFrame):
        self.factor_data = factor_data
        self.price_df = price_df
        # 预计算 N 日收益
        self._return_cache: Dict[int, pd.DataFrame] = {}

    def _get_forward_return(self, n: int) -> pd.DataFrame:
        """计算未来 N 日收益率"""
        if n not in self._return_cache:
            self._return_cache[n] = self.price_df.pct_change(n).shift(-n)
        return self._return_cache[n]

    # ------------------------------------------------------------------
    # IC 分析
    # ------------------------------------------------------------------
    def calc_ic_series(self, factor_name: str, horizon: int = 5,
                       method: str = "spearman") -> pd.Series:
        """
        计算每个截面日的 IC。

        Args:
            factor_name: 因子名
            horizon: 收益计算天数
            method: "spearman"(秩相关, 默认) 或 "pearson"

        Returns:
            pd.Series(index=dates, values=IC)
        """
        fdf = self.factor_data[factor_name]
        ret = self._get_forward_return(horizon)

        ic_list = []
        for date in fdf.index:
            if date not in ret.index:
                continue
            f_row = fdf.loc[date].dropna()
            r_row = ret.loc[date].dropna()
            common = f_row.index.intersection(r_row.index)
            if len(common) < 30:
                ic_list.append((date, np.nan))
                continue

            if method == "spearman":
                corr, _ = stats.spearmanr(f_row[common], r_row[common])
            else:
                corr, _ = stats.pearsonr(f_row[common], r_row[common])
            ic_list.append((date, corr))

        return pd.Series(dict(ic_list))

    def calc_ic_summary(self, factor_name: str, horizon: int = 5) -> dict:
        """计算 IC 汇总统计"""
        ic = self.calc_ic_series(factor_name, horizon)
        ic_clean = ic.dropna()
        if ic_clean.empty:
            return {"factor": factor_name, "ic_mean": np.nan, "ic_std": np.nan,
                    "ir": np.nan, "ic_positive_ratio": np.nan, "count": 0}
        return {
            "factor": factor_name,
            "ic_mean": round(ic_clean.mean(), 4),
            "ic_std": round(ic_clean.std(), 4),
            "ir": round(ic_clean.mean() / ic_clean.std(), 4) if ic_clean.std() > 0 else np.nan,
            "ic_positive_ratio": round((ic_clean > 0).mean(), 4),
            "count": len(ic_clean),
        }

    # ------------------------------------------------------------------
    # 分组回测
    # ------------------------------------------------------------------
    def group_backtest(self, factor_name: str, n_groups: int = 5,
                       horizon: int = 5) -> pd.DataFrame:
        """
        按因子值分组，计算各组的平均未来收益。

        Returns:
            DataFrame(index=dates, columns=[G1, G2, ..., GN, long_short])
        """
        fdf = self.factor_data[factor_name]
        ret = self._get_forward_return(horizon)

        records = []
        for date in fdf.index:
            if date not in ret.index:
                continue
            f_row = fdf.loc[date].dropna()
            r_row = ret.loc[date].dropna()
            common = f_row.index.intersection(r_row.index)
            if len(common) < n_groups * 5:
                continue

            # 分组
            ranks = f_row[common].rank(pct=True)
            row_data = {"date": date}
            for g in range(n_groups):
                lo = g / n_groups
                hi = (g + 1) / n_groups
                mask = (ranks > lo) & (ranks <= hi) if g > 0 else (ranks <= hi)
                g_codes = mask[mask].index
                row_data[f"G{g+1}"] = r_row[g_codes].mean()

            # 多空组合
            row_data["long_short"] = row_data[f"G{n_groups}"] - row_data["G1"]
            records.append(row_data)

        result = pd.DataFrame(records).set_index("date")
        return result

    def group_summary(self, factor_name: str, n_groups: int = 5,
                      horizon: int = 5) -> dict:
        """分组回测汇总"""
        gb = self.group_backtest(factor_name, n_groups, horizon)
        if gb.empty:
            return {"factor": factor_name}
        summary = {"factor": factor_name}
        for col in gb.columns:
            cumret = (1 + gb[col]).cumprod()
            total_ret = cumret.iloc[-1] - 1 if len(cumret) > 0 else 0
            ann_ret = (1 + total_ret) ** (252 / max(len(gb), 1)) - 1
            summary[f"{col}_total"] = round(total_ret, 4)
            summary[f"{col}_annual"] = round(ann_ret, 4)
        return summary

    # ------------------------------------------------------------------
    # IC 衰减分析
    # ------------------------------------------------------------------
    def ic_decay(self, factor_name: str,
                 horizons: tuple = (1, 3, 5, 10, 20)) -> pd.DataFrame:
        """不同持仓天数的 IC 均值"""
        rows = []
        for h in horizons:
            s = self.calc_ic_summary(factor_name, horizon=h)
            rows.append({"horizon": h, "ic_mean": s["ic_mean"], "ir": s["ir"]})
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------
    # 完整报告
    # ------------------------------------------------------------------
    def full_report(self, horizon: int = 5, n_groups: int = 5) -> Dict[str, dict]:
        """
        对所有因子生成完整报告。

        Returns:
            Dict[factor_name, {"ic": {...}, "group": {...}, "decay": DataFrame}]
        """
        report = {}
        for fname in self.factor_data:
            print(f"  评估因子: {fname}")
            ic_info = self.calc_ic_summary(fname, horizon)
            grp_info = self.group_summary(fname, n_groups, horizon)
            decay = self.ic_decay(fname)
            report[fname] = {
                "ic": ic_info,
                "group": grp_info,
                "decay": decay,
            }
        return report

    def summary_table(self, horizon: int = 5) -> pd.DataFrame:
        """所有因子的 IC/IR 汇总表"""
        rows = []
        for fname in self.factor_data:
            rows.append(self.calc_ic_summary(fname, horizon))
        df = pd.DataFrame(rows).set_index("factor")
        return df.sort_values("ir", ascending=False, key=abs)

    # ------------------------------------------------------------------
    # 可视化（生成 HTML 报告）
    # ------------------------------------------------------------------
    @staticmethod
    def generate_html_report(report: Dict[str, dict],
                             save_path: str = "factors/reports/factor_report.html"):
        """生成因子研究 HTML 报告"""
        import os
        os.makedirs(os.path.dirname(save_path), exist_ok=True)

        html_parts = [
            "<!DOCTYPE html><html><head><meta charset='utf-8'>",
            "<title>因子研究报告</title>",
            "<style>",
            "body{font-family:'Microsoft YaHei',sans-serif;margin:20px;background:#f5f5f5}",
            "h1{color:#333}h2{color:#555;border-bottom:2px solid #ddd;padding-bottom:5px}",
            "table{border-collapse:collapse;width:100%;margin:10px 0}",
            "th,td{border:1px solid #ddd;padding:8px;text-align:right}",
            "th{background:#4CAF50;color:white}",
            "tr:nth-child(even){background:#f2f2f2}",
            ".good{color:#4CAF50;font-weight:bold}.bad{color:#f44336;font-weight:bold}",
            ".section{background:white;padding:15px;margin:15px 0;border-radius:8px;box-shadow:0 2px 4px rgba(0,0,0,0.1)}",
            "</style></head><body>",
            f"<h1>因子研究报告</h1>",
            f"<p>共 {len(report)} 个因子</p>",
        ]

        # IC 汇总表
        html_parts.append("<div class='section'><h2>IC / IR 汇总</h2><table>")
        html_parts.append("<tr><th>因子</th><th>IC均值</th><th>IC标准差</th>"
                          "<th>IR</th><th>IC>0占比</th><th>样本数</th></tr>")
        sorted_factors = sorted(report.items(),
                                key=lambda x: abs(x[1]["ic"].get("ir", 0) or 0),
                                reverse=True)
        for fname, data in sorted_factors:
            ic = data["ic"]
            ir_val = ic.get("ir", 0) or 0
            ir_cls = "good" if abs(ir_val) > 0.5 else ("bad" if abs(ir_val) < 0.2 else "")
            html_parts.append(
                f"<tr><td style='text-align:left'>{fname}</td>"
                f"<td>{ic.get('ic_mean','')}</td>"
                f"<td>{ic.get('ic_std','')}</td>"
                f"<td class='{ir_cls}'>{ir_val}</td>"
                f"<td>{ic.get('ic_positive_ratio','')}</td>"
                f"<td>{ic.get('count','')}</td></tr>"
            )
        html_parts.append("</table></div>")

        # 分组回测
        html_parts.append("<div class='section'><h2>分组回测（多空收益）</h2><table>")
        html_parts.append("<tr><th>因子</th><th>多空累计收益</th><th>多空年化</th></tr>")
        for fname, data in sorted_factors:
            grp = data.get("group", {})
            ls_total = grp.get("long_short_total", "")
            ls_ann = grp.get("long_short_annual", "")
            cls = "good" if isinstance(ls_total, (int, float)) and ls_total > 0 else "bad"
            html_parts.append(
                f"<tr><td style='text-align:left'>{fname}</td>"
                f"<td class='{cls}'>{ls_total}</td>"
                f"<td class='{cls}'>{ls_ann}</td></tr>"
            )
        html_parts.append("</table></div>")

        # IC 衰减
        html_parts.append("<div class='section'><h2>IC 衰减分析（各持仓天数的IC均值）</h2>")
        for fname, data in sorted_factors[:10]:  # 只展示前 10 个
            decay = data.get("decay")
            if decay is None or decay.empty:
                continue
            html_parts.append(f"<h3>{fname}</h3><table>")
            html_parts.append("<tr><th>持仓天数</th><th>IC均值</th><th>IR</th></tr>")
            for _, row in decay.iterrows():
                html_parts.append(
                    f"<tr><td>{int(row['horizon'])}</td>"
                    f"<td>{row['ic_mean']}</td><td>{row['ir']}</td></tr>"
                )
            html_parts.append("</table>")
        html_parts.append("</div>")

        html_parts.append("</body></html>")

        with open(save_path, "w", encoding="utf-8") as f:
            f.write("\n".join(html_parts))
        print(f"因子报告已生成: {save_path}")
