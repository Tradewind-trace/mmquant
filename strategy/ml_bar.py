# -*- coding: utf-8 -*-
"""
中证500 XGBoost 截面选股策略（bar级，周频调仓）

设计目标：
1. 股票池：中证500
2. 标签：未来5日收益的截面二分类标签（上30%=1，下30%=0，中间样本丢弃）
3. 训练区间：2023-01-01 ~ 2024-12-31
4. 验证区间：2025-01-01 ~ 2025-06-30
5. 测试区间：2025-07-01 ~ 2025-12-31
6. 调仓方式：每周最后一个交易日生成信号，下一交易日开盘执行

注意：
- 当前使用的是“当前中证500成分股”的静态股票池，不是历史成分股回放。
- 这是一版可跑的初级策略骨架，重点是打通样本、训练、打分、回测闭环。
"""

import json
import os
from typing import Dict, List

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score
from xgboost import XGBClassifier

from core.models import BacktestStrategy, TradeSignal
from data.db import get_conn, save_daily_klines
from data.market_data import get_stock_pool, load_kline_panel
from factors.base import FactorEngine, get_default_factors


_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARTIFACT_DIR = os.path.join(_ROOT, "ml_artifacts")

FIELD_MAP = {
    "listing_date": "J_start",
    "is_st": "IsSTGP",
    "name": "Name",
    "industry_name": "rs_hyname",
    "total_shares": "J_zgb",
}

DEFAULT_CONFIG = {
    "sector_name": "中证500",
    "hold_days": 5,
    "top_k": 20,
    "new_stock_days": 375,
    "label_top_quantile": 0.7,
    "label_bottom_quantile": 0.3,
    "train_start": "20230101",
    "train_end": "20241231",
    "valid_start": "20250101",
    "valid_end": "20250630",
    "test_start": "20250701",
    "test_end": "20251231",
    "lookback_days": 120,
    "sample_rows": 200,
    "rolling_retrain": "monthly",
    "size_bucket_num": 5,
    "xgb": {
        "n_estimators": 300,
        "max_depth": 4,
        "learning_rate": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "objective": "binary:logistic",
        "eval_metric": "logloss",
        "random_state": 42,
        "n_jobs": 4,
    },
}


def _get_int(data: Dict, key: str) -> int:
    val = data.get(key)
    if val is None:
        return 0
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return 0


def _to_timestamp(yyyymmdd: int) -> pd.Timestamp:
    if yyyymmdd <= 0:
        return pd.NaT
    return pd.to_datetime(str(yyyymmdd), format="%Y%m%d", errors="coerce")


def _stack_field(df: pd.DataFrame, name: str) -> pd.DataFrame:
    stacked = df.stack(future_stack=True).rename(name).reset_index()
    cols = list(stacked.columns)
    return stacked.rename(columns={cols[0]: "date", cols[1]: "code"})


class Csi500XGBoostBacktestStrategy(BacktestStrategy):
    """中证500 周频 XGBoost 截面选股回测策略。"""

    def __init__(self, config=None):
        merged = dict(DEFAULT_CONFIG)
        if config:
            for key, value in config.items():
                if key == "xgb" and isinstance(value, dict):
                    merged["xgb"] = {**DEFAULT_CONFIG["xgb"], **value}
                else:
                    merged[key] = value
        super().__init__(merged)
        self.hold_days = self.config["hold_days"]
        self.top_k = self.config["top_k"]
        self.feature_names: List[str] = [factor.name for factor in get_default_factors()] + ["log_market_cap_z"]
        self.score_panel = pd.DataFrame()
        self.targets_by_date: Dict[pd.Timestamp, List[str]] = {}
        self.monthly_models: Dict[str, str] = {}
        self.model = None
        os.makedirs(ARTIFACT_DIR, exist_ok=True)

    def load_data(self, start_time, end_time):
        start_ts = pd.Timestamp(start_time)
        end_ts = pd.Timestamp(end_time)
        data_start = (pd.Timestamp(self.config["train_start"]) - pd.Timedelta(days=self.config["lookback_days"])).strftime("%Y%m%d")
        data_end = max(end_ts, pd.Timestamp(self.config["test_end"]))

        pool = self._get_csi500_pool()
        if not pool:
            print(f"获取股票池失败：{self.config['sector_name']}")
            return {}, pd.DatetimeIndex([])
        print(f"股票池：{self.config['sector_name']} | {len(pool)} 只")

        print(f"准备日线数据：{data_start} ~ {data_end.strftime('%Y%m%d')}")
        raw = self._ensure_market_data(pool, data_start, data_end.strftime("%Y%m%d"))
        if not raw or "Close" not in raw:
            print("日线数据加载失败")
            return {}, pd.DatetimeIndex([])

        stock_data = self._build_stock_data(raw)
        trading_days = self._build_trading_days(stock_data, start_ts, end_ts)
        if len(trading_days) == 0:
            print("回测区间内没有可用交易日")
            return {}, pd.DatetimeIndex([])

        print("构建训练样本面板...")
        panel = self._build_panel(raw, pool)
        if panel.empty:
            print("样本面板为空")
            return {}, pd.DatetimeIndex([])

        self._export_sample_panel(panel)

        print("训练 XGBoost 模型...")
        self.score_panel = self._generate_monthly_scores(panel)
        self._report_split_metrics(self.score_panel)

        print("构建周频调仓目标...")
        self.targets_by_date = self._build_weekly_targets(self.score_panel, trading_days)
        self._export_weekly_targets()

        print(f"策略准备完成：交易日 {len(trading_days)} | 调仓点 {len(self.targets_by_date)}")
        return stock_data, trading_days

    def on_bar(self, day_idx, trading_days, stock_data, portfolio):
        date = trading_days[day_idx]
        targets = self.targets_by_date.get(date)
        if targets is None:
            return []

        signals = []

        for code, pos in portfolio["positions"].items():
            signals.append(TradeSignal(
                action="sell",
                code=code,
                price=0,
                amount=pos["amount"],
                reason="周频调仓卖出",
            ))

        if not targets:
            return signals

        slot_value = portfolio["total_equity"] / max(len(targets), 1)
        for code in targets:
            if code not in stock_data or date not in stock_data[code].index:
                continue
            ref_close = float(stock_data[code].loc[date, "Close"])
            if not np.isfinite(ref_close) or ref_close <= 0:
                continue
            amount = int(slot_value // (ref_close * 100)) * 100
            if amount < 100:
                continue
            signals.append(TradeSignal(
                action="buy",
                code=code,
                price=ref_close,
                amount=amount,
                reason="XGBoost 截面高分买入",
            ))

        return signals

    def _build_stock_data(self, raw: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
        stock_data = {}
        close_df = raw["Close"]
        for code in close_df.columns:
            single = pd.DataFrame({
                "Open": pd.to_numeric(raw["Open"][code], errors="coerce"),
                "High": pd.to_numeric(raw["High"][code], errors="coerce"),
                "Low": pd.to_numeric(raw["Low"][code], errors="coerce"),
                "Close": pd.to_numeric(raw["Close"][code], errors="coerce"),
                "Volume": pd.to_numeric(raw["Volume"][code], errors="coerce"),
            }).dropna(how="all")
            if single.empty:
                continue
            stock_data[code] = single.sort_index()
        return stock_data

    def _build_trading_days(self, stock_data: Dict[str, pd.DataFrame], start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DatetimeIndex:
        all_dates = set()
        for df in stock_data.values():
            all_dates.update(df.index)
        trading_days = pd.DatetimeIndex(sorted(all_dates))
        return trading_days[(trading_days >= start_ts) & (trading_days <= end_ts)]

    def _build_panel(self, raw: Dict[str, pd.DataFrame], pool: List[str]) -> pd.DataFrame:
        factor_engine = FactorEngine(get_default_factors())
        panel = factor_engine.compute_to_panel(raw)
        panel["date"] = pd.to_datetime(panel["date"])

        close_df = raw["Close"].apply(pd.to_numeric, errors="coerce")
        volume_df = raw["Volume"].apply(pd.to_numeric, errors="coerce")
        panel = panel.merge(_stack_field(close_df, "close"), on=["date", "code"], how="left")

        forward_return = close_df.pct_change(self.hold_days, fill_method=None).shift(-self.hold_days)
        panel = panel.merge(_stack_field(forward_return, "forward_return_5d"), on=["date", "code"], how="left")
        panel = panel.merge(_stack_field(volume_df, "volume"), on=["date", "code"], how="left")

        security_info = self._fetch_security_info(pool)
        info_df = pd.DataFrame(security_info)
        panel = panel.merge(info_df, on="code", how="left")

        panel["listed_days"] = (panel["date"] - panel["listing_ts"]).dt.days
        panel["is_suspended"] = panel["volume"].fillna(0) <= 0
        panel["market_cap"] = panel["close"] * panel["total_shares"].replace(0, np.nan)
        panel["log_market_cap"] = np.log(panel["market_cap"].clip(lower=1))
        panel = panel[~panel["is_st"].fillna(True)].copy()
        panel = panel[panel["listed_days"] >= self.config["new_stock_days"]].copy()
        panel = panel[~panel["is_suspended"]].copy()
        panel["size_bucket"] = self._make_size_bucket(panel)
        panel["neutral_return_5d"] = self._make_neutral_return(panel)
        panel["log_market_cap_z"] = self._cross_section_zscore(panel, "log_market_cap")

        panel[self.feature_names] = panel[self.feature_names].replace([np.inf, -np.inf], np.nan)
        panel = self._clean_features(panel)
        panel["label"] = self._make_binary_labels(panel)
        panel = panel.sort_values(["date", "code"]).reset_index(drop=True)
        return panel

    def _fetch_security_info(self, pool: List[str]) -> List[Dict]:
        db_info = self._load_security_info_from_db(pool)
        rows = []
        total = len(pool)
        for idx, code in enumerate(pool):
            cached = db_info.get(code)
            if cached is not None:
                rows.append(cached)
            else:
                rows.append({
                    "code": code,
                    "name": "",
                    "is_st": False,
                    "listing_ts": pd.NaT,
                    "industry_name": "UNKNOWN",
                    "total_shares": 0.0,
                })
            if (idx + 1) % 100 == 0 or idx + 1 == total:
                print(f"  基础信息进度：{idx + 1}/{total}")
        return rows

    def _load_security_info_from_db(self, pool: List[str]) -> Dict[str, Dict]:
        snapshot_map: Dict[str, Dict] = {}
        share_map: Dict[str, float] = {}
        batch_size = 200

        def _loads_payload(value):
            if isinstance(value, dict):
                return value
            if not value:
                return {}
            try:
                return json.loads(value)
            except Exception:
                return {}

        try:
            with get_conn() as conn:
                for idx in range(0, len(pool), batch_size):
                    batch = pool[idx:idx + batch_size]
                    placeholders = ", ".join(["%s"] * len(batch))
                    sql_basic = (
                        "SELECT code, name, is_st, listing_date, total_shares, fields_json, snapshot_date "
                        f"FROM stock_basic_snapshot WHERE code IN ({placeholders}) ORDER BY snapshot_date DESC"
                    )
                    with conn.cursor() as cur:
                        cur.execute(sql_basic, batch)
                        basic_rows = cur.fetchall()
                    for code, name, is_st, listing_date, total_shares, fields_json, _ in basic_rows:
                        if code in snapshot_map:
                            continue
                        payload = _loads_payload(fields_json)
                        stock_basic = payload.get("stock_basic", payload)
                        snapshot_map[code] = {
                            "code": code,
                            "name": name or stock_basic.get("name", ""),
                            "is_st": bool(is_st),
                            "listing_ts": pd.to_datetime(listing_date) if listing_date else _to_timestamp(_get_int(stock_basic, "list_date")),
                            "industry_name": str(stock_basic.get("industry") or payload.get("industry_name") or "UNKNOWN"),
                            "total_shares": float(total_shares or 0),
                        }

                    sql_share = (
                        "SELECT code, fields_json, query_date FROM share_structure "
                        f"WHERE code IN ({placeholders}) ORDER BY query_date DESC"
                    )
                    with conn.cursor() as cur:
                        cur.execute(sql_share, batch)
                        share_rows = cur.fetchall()
                    for code, fields_json, _ in share_rows:
                        if code in share_map:
                            continue
                        payload = _loads_payload(fields_json)
                        share_map[code] = float(payload.get("total_share") or 0)
        except Exception as exc:
            print(f"读取 MySQL 基础快照失败：{exc}")
            return {}

        for code, info in snapshot_map.items():
            if (not info.get("total_shares")) and code in share_map:
                info["total_shares"] = share_map[code]
            if not info.get("total_shares"):
                info["total_shares"] = 1.0

        return snapshot_map

    def _clean_features(self, panel: pd.DataFrame) -> pd.DataFrame:
        for feature in self.feature_names:
            by_date = panel.groupby("date")[feature]
            lower = by_date.transform(lambda s: s.quantile(0.01))
            upper = by_date.transform(lambda s: s.quantile(0.99))
            clipped = panel[feature].clip(lower=lower, upper=upper)
            median = clipped.groupby(panel["date"]).transform("median")
            filled = clipped.fillna(median)
            mean = filled.groupby(panel["date"]).transform("mean")
            std = filled.groupby(panel["date"]).transform("std").replace(0, np.nan)
            panel[feature] = ((filled - mean) / std).fillna(0.0)
        return panel

    def _make_binary_labels(self, panel: pd.DataFrame) -> pd.Series:
        top_q = self.config["label_top_quantile"]
        bottom_q = self.config["label_bottom_quantile"]

        def label_one_day(ret: pd.Series) -> pd.Series:
            label = pd.Series(np.nan, index=ret.index, dtype=float)
            valid = ret.dropna()
            if len(valid) < 20:
                return label
            hi = valid.quantile(top_q)
            lo = valid.quantile(bottom_q)
            label[ret >= hi] = 1.0
            label[ret <= lo] = 0.0
            return label

        return panel.groupby("date")["neutral_return_5d"].transform(label_one_day)

    def _generate_monthly_scores(self, panel: pd.DataFrame) -> pd.DataFrame:
        scored = panel.copy()
        scored["score"] = np.nan
        start_month = pd.Timestamp(self.config["valid_start"]).to_period("M")
        end_month = pd.Timestamp(self.config["test_end"]).to_period("M")
        months = pd.period_range(start=start_month, end=end_month, freq="M")
        models_dir = os.path.join(ARTIFACT_DIR, "monthly_models")
        os.makedirs(models_dir, exist_ok=True)

        for month in months:
            month_start = month.to_timestamp()
            month_end = month.end_time.normalize()
            train_end = month_start - pd.Timedelta(days=1)

            train_df = scored[
                (scored["date"] >= pd.Timestamp(self.config["train_start"]))
                & (scored["date"] <= train_end)
                & scored["label"].notna()
            ].copy()
            pred_mask = (scored["date"] >= month_start) & (scored["date"] <= month_end)
            pred_df = scored.loc[pred_mask].copy()
            if train_df.empty or pred_df.empty:
                continue

            model = XGBClassifier(**self.config["xgb"])
            model.fit(train_df[self.feature_names], train_df["label"], verbose=False)
            scored.loc[pred_mask, "score"] = model.predict_proba(pred_df[self.feature_names])[:, 1]

            month_tag = month.strftime("%Y%m")
            model_path = os.path.join(models_dir, f"csi500_xgb_{month_tag}.json")
            model.save_model(model_path)
            self.monthly_models[month_tag] = model_path
            self.model = model
            print(f"  月度重训完成：{month_tag} | 训练样本={len(train_df)} | 预测样本={len(pred_df)}")

        return scored

    def _build_weekly_targets(self, panel: pd.DataFrame, trading_days: pd.DatetimeIndex) -> Dict[pd.Timestamp, List[str]]:
        start_ts = max(trading_days.min(), pd.Timestamp(self.config["test_start"]))
        end_ts = min(trading_days.max(), pd.Timestamp(self.config["test_end"]))
        signal_days = self._get_week_end_signal_days(trading_days)
        signal_days = [day for day in signal_days if start_ts <= day <= end_ts]

        targets = {}
        for day in signal_days:
            daily = panel[(panel["date"] == day) & panel["score"].notna()].copy()
            if daily.empty:
                targets[day] = []
                continue
            daily = daily.sort_values("score", ascending=False)
            targets[day] = daily.head(self.top_k)["code"].tolist()
        return targets

    def _get_week_end_signal_days(self, trading_days: pd.DatetimeIndex) -> List[pd.Timestamp]:
        signal_days = []
        for idx, day in enumerate(trading_days):
            if idx == len(trading_days) - 1:
                signal_days.append(day)
                continue
            next_day = trading_days[idx + 1]
            day_iso = day.isocalendar()
            next_iso = next_day.isocalendar()
            if (day_iso.year, day_iso.week) != (next_iso.year, next_iso.week):
                signal_days.append(day)
        return signal_days

    def _cross_section_zscore(self, panel: pd.DataFrame, column: str) -> pd.Series:
        grouped = panel.groupby("date")[column]
        mean = grouped.transform("mean")
        std = grouped.transform("std").replace(0, np.nan)
        return ((panel[column] - mean) / std).fillna(0.0)

    def _make_size_bucket(self, panel: pd.DataFrame) -> pd.Series:
        bucket_num = self.config["size_bucket_num"]

        def bucket_one_day(series: pd.Series) -> pd.Series:
            rank = series.rank(method="first")
            try:
                return pd.qcut(rank, q=bucket_num, labels=False, duplicates="drop")
            except ValueError:
                return pd.Series(np.nan, index=series.index)

        return panel.groupby("date", group_keys=False)["log_market_cap"].apply(bucket_one_day)

    def _make_neutral_return(self, panel: pd.DataFrame) -> pd.Series:
        neutral = panel["forward_return_5d"].copy()
        industry_mean = panel.groupby(["date", "industry_name"])["forward_return_5d"].transform("mean")
        neutral = neutral - industry_mean
        size_mean = neutral.groupby([panel["date"], panel["size_bucket"]]).transform("mean")
        neutral = neutral - size_mean.fillna(0)
        return neutral

    def _split_mask(self, panel: pd.DataFrame, start: str, end: str, labeled_only: bool) -> pd.Series:
        start_ts = pd.Timestamp(start)
        end_ts = pd.Timestamp(end)
        mask = (panel["date"] >= start_ts) & (panel["date"] <= end_ts)
        if labeled_only:
            mask &= panel["label"].notna()
        return mask

    def _report_split_metrics(self, panel: pd.DataFrame):
        print("\n==== 样本分区评估 ====")
        split_defs = [
            ("train", self.config["train_start"], self.config["train_end"]),
            ("valid", self.config["valid_start"], self.config["valid_end"]),
            ("test", self.config["test_start"], self.config["test_end"]),
        ]
        for name, start, end in split_defs:
            labeled_mask = self._split_mask(panel, start, end, labeled_only=True)
            labeled_df = panel.loc[labeled_mask]
            score_mask = self._split_mask(panel, start, end, labeled_only=False) & panel["forward_return_5d"].notna()
            score_df = panel.loc[score_mask]

            auc_value = np.nan
            auc_df = labeled_df[labeled_df["score"].notna()].copy()
            if not auc_df.empty and auc_df["label"].nunique() > 1:
                auc_value = roc_auc_score(auc_df["label"], auc_df["score"])

            ic_daily = []
            for _, daily in score_df.groupby("date"):
                if len(daily) < 20:
                    continue
                corr = daily["score"].corr(daily["neutral_return_5d"], method="spearman")
                if pd.notna(corr):
                    ic_daily.append(corr)
            ic_mean = float(np.mean(ic_daily)) if ic_daily else np.nan

            print(
                f"{name:5s} | 样本={len(labeled_df):6d} | "
                f"AUC={auc_value if pd.notna(auc_value) else float('nan'):.4f} | "
                f"IC均值={ic_mean if pd.notna(ic_mean) else float('nan'):.4f}"
            )
        print("====================\n")

    def _export_sample_panel(self, panel: pd.DataFrame):
        sample_cols = [
            "date", "code", "name", "industry_name", "market_cap",
            "forward_return_5d", "neutral_return_5d", "label"
        ] + self.feature_names
        sample_path = os.path.join(ARTIFACT_DIR, "csi500_ml_panel_sample.csv")
        panel[sample_cols].head(self.config["sample_rows"]).to_csv(sample_path, index=False, encoding="utf-8-sig")
        print(f"样本面板已导出：{sample_path}")

    def _export_weekly_targets(self):
        preview_path = os.path.join(ARTIFACT_DIR, "csi500_weekly_targets_preview.json")
        preview = {
            str(day.date()): codes
            for day, codes in self.targets_by_date.items()
        }
        with open(preview_path, "w", encoding="utf-8") as f:
            json.dump(preview, f, ensure_ascii=False, indent=2)
        print(f"调仓预览已导出：{preview_path}")

    def _get_csi500_pool(self) -> List[str]:
        return get_stock_pool("csi500")

    def _ensure_market_data(self, pool: List[str], start_time: str, end_time: str) -> Dict[str, pd.DataFrame]:
        db_raw = self._load_kline_from_db(pool, start_time, end_time)
        db_close = db_raw.get("Close") if db_raw else None
        if db_close is not None and not db_close.empty:
            latest_db = pd.Timestamp(db_close.index.max())
            if latest_db >= pd.Timestamp(end_time) - pd.Timedelta(days=7):
                print(f"使用 MySQL 日线数据，最新日期：{latest_db.date()}")
                return db_raw

        print("MySQL 日线不足，直接使用当前已补库数据继续运行")
        return load_kline_panel(pool, start_time, end_time, fields=["Open", "High", "Low", "Close", "Volume", "Amount"])

    def _load_kline_from_db(self, pool: List[str], start_time: str, end_time: str) -> Dict[str, pd.DataFrame]:
        frames = []
        start_date = pd.Timestamp(start_time).date()
        end_date = pd.Timestamp(end_time).date()
        batch_size = 100

        try:
            with get_conn() as conn:
                for idx in range(0, len(pool), batch_size):
                    batch = pool[idx:idx + batch_size]
                    placeholders = ", ".join(["%s"] * len(batch))
                    sql = (
                        "SELECT code, trade_date, open, high, low, close, volume, amount "
                        f"FROM daily_kline WHERE code IN ({placeholders}) "
                        "AND trade_date BETWEEN %s AND %s"
                    )
                    params = list(batch) + [start_date, end_date]
                    with conn.cursor() as cur:
                        cur.execute(sql, params)
                        rows = cur.fetchall()
                    if rows:
                        frames.append(pd.DataFrame(rows, columns=[
                            "code", "trade_date", "Open", "High", "Low", "Close", "Volume", "Amount"
                        ]))
        except Exception as e:
            print(f"读取 MySQL 日线失败：{e}")
            return {}

        if not frames:
            return {}

        df = pd.concat(frames, ignore_index=True)
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        numeric_cols = ["Open", "High", "Low", "Close", "Volume", "Amount"]
        df[numeric_cols] = df[numeric_cols].apply(pd.to_numeric, errors="coerce")
        raw = {}
        for field in ["Open", "High", "Low", "Close", "Volume", "Amount"]:
            pivot = df.pivot(index="trade_date", columns="code", values=field).sort_index()
            raw[field] = pivot
        return raw

    def _save_raw_to_mysql(self, raw: Dict[str, pd.DataFrame]):
        if not raw or "Close" not in raw:
            return
        codes = list(raw["Close"].columns)
        dates = list(raw["Close"].index)
        records = []
        amount_df = raw.get("Amount")
        for date in dates:
            date_str = pd.Timestamp(date).strftime("%Y-%m-%d")
            for code in codes:
                close_val = raw["Close"].at[date, code] if code in raw["Close"].columns else np.nan
                if pd.isna(close_val):
                    continue
                open_val = raw["Open"].at[date, code] if code in raw["Open"].columns else np.nan
                high_val = raw["High"].at[date, code] if code in raw["High"].columns else np.nan
                low_val = raw["Low"].at[date, code] if code in raw["Low"].columns else np.nan
                volume_val = raw["Volume"].at[date, code] if code in raw["Volume"].columns else np.nan
                amount_val = amount_df.at[date, code] if amount_df is not None and code in amount_df.columns else 0
                records.append({
                    "code": code,
                    "trade_date": date_str,
                    "open": float(open_val) if pd.notna(open_val) else 0,
                    "high": float(high_val) if pd.notna(high_val) else 0,
                    "low": float(low_val) if pd.notna(low_val) else 0,
                    "close": float(close_val) if pd.notna(close_val) else 0,
                    "volume": int(volume_val) if pd.notna(volume_val) else 0,
                    "amount": float(amount_val) if pd.notna(amount_val) else 0,
                    "pre_close": 0,
                })
        save_daily_klines(records)
        print(f"已写入 MySQL 日线：{len(records)} 条")
