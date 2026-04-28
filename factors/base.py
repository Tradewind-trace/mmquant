# -*- coding: utf-8 -*-
"""
因子基类 & 内置量价因子

设计思路：
  - FactorBase：所有因子的基类，定义 name / compute(df) 接口
  - 每个 compute(df) 接收一只股票的 OHLCV DataFrame，返回一列 pd.Series
  - FactorEngine 批量计算多只股票、多因子，输出 MultiIndex DataFrame

内置因子覆盖 A 股最常用的量价类因子：
  - 动量：MOM_N, ROC_N
  - 波动：VOLATILITY_N, ATR_N
  - 成交量：VOLUME_RATIO_N, OBV
  - 换手/量价背离：PRICE_VOLUME_CORR_N
  - 技术：RSI_N, MACD, BIAS_N
"""
import numpy as np
import pandas as pd
from abc import ABC, abstractmethod
from typing import Dict, List, Optional


# =====================================================================
# 因子基类
# =====================================================================
class FactorBase(ABC):
    """因子抽象基类"""

    @property
    @abstractmethod
    def name(self) -> str:
        """因子名称（唯一标识）"""
        ...

    @abstractmethod
    def compute(self, df: pd.DataFrame) -> pd.Series:
        """
        计算单只股票的因子值。

        Args:
            df: 至少包含 Open / High / Low / Close / Volume 列的 DataFrame，
                index 为 DatetimeIndex。

        Returns:
            与 df.index 同长度的 pd.Series。
        """
        ...

    def __repr__(self):
        return f"<Factor: {self.name}>"


# =====================================================================
# 内置量价因子
# =====================================================================

class MomentumFactor(FactorBase):
    """N 日动量 = close / close.shift(n) - 1"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"MOM_{self._n}"
    def compute(self, df):
        return df["Close"] / df["Close"].shift(self._n) - 1


class ROCFactor(FactorBase):
    """N 日变化率 (Rate of Change)"""
    def __init__(self, n: int = 12):
        self._n = n
    @property
    def name(self): return f"ROC_{self._n}"
    def compute(self, df):
        return (df["Close"] - df["Close"].shift(self._n)) / df["Close"].shift(self._n)


class VolatilityFactor(FactorBase):
    """N 日收益率标准差（年化）"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"VOL_{self._n}"
    def compute(self, df):
        ret = df["Close"].pct_change(fill_method=None)
        return ret.rolling(self._n).std() * np.sqrt(252)


class ATRFactor(FactorBase):
    """N 日 Average True Range（标准化）"""
    def __init__(self, n: int = 14):
        self._n = n
    @property
    def name(self): return f"ATR_{self._n}"
    def compute(self, df):
        h_l = df["High"] - df["Low"]
        h_pc = (df["High"] - df["Close"].shift(1)).abs()
        l_pc = (df["Low"] - df["Close"].shift(1)).abs()
        tr = pd.concat([h_l, h_pc, l_pc], axis=1).max(axis=1)
        atr = tr.rolling(self._n).mean()
        return atr / df["Close"]  # 标准化


class VolumeRatioFactor(FactorBase):
    """量比 = Volume / Volume.rolling(N).mean()"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"VRATIO_{self._n}"
    def compute(self, df):
        return df["Volume"] / df["Volume"].rolling(self._n).mean()


class OBVFactor(FactorBase):
    """OBV (On-Balance Volume) 标准化"""
    @property
    def name(self): return "OBV"
    def compute(self, df):
        direction = np.sign(df["Close"].diff())
        obv = (direction * df["Volume"]).cumsum()
        # 用 Z-score 标准化
        return (obv - obv.rolling(60, min_periods=20).mean()) / obv.rolling(60, min_periods=20).std()


class PriceVolumeCorrelation(FactorBase):
    """N 日价量相关系数"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"PV_CORR_{self._n}"
    def compute(self, df):
        return df["Close"].rolling(self._n).corr(df["Volume"])


class RSIFactor(FactorBase):
    """RSI 指标"""
    def __init__(self, n: int = 14):
        self._n = n
    @property
    def name(self): return f"RSI_{self._n}"
    def compute(self, df):
        delta = df["Close"].diff()
        gain = delta.clip(lower=0)
        loss = (-delta).clip(lower=0)
        avg_gain = gain.ewm(span=self._n, adjust=False).mean()
        avg_loss = loss.ewm(span=self._n, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - 100 / (1 + rs)


class MACDFactor(FactorBase):
    """MACD 柱状线 / Close（标准化）"""
    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9):
        self._fast, self._slow, self._signal = fast, slow, signal
    @property
    def name(self): return "MACD"
    def compute(self, df):
        ema_fast = df["Close"].ewm(span=self._fast, adjust=False).mean()
        ema_slow = df["Close"].ewm(span=self._slow, adjust=False).mean()
        dif = ema_fast - ema_slow
        dea = dif.ewm(span=self._signal, adjust=False).mean()
        macd_bar = (dif - dea) * 2
        return macd_bar / df["Close"]


class BIASFactor(FactorBase):
    """乖离率 = (Close - MA_N) / MA_N"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"BIAS_{self._n}"
    def compute(self, df):
        ma = df["Close"].rolling(self._n).mean()
        return (df["Close"] - ma) / ma


class TurnoverFactor(FactorBase):
    """N 日平均换手率（需要 Amount 和 Close * Volume 近似流通市值）"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"TURN_{self._n}"
    def compute(self, df):
        if "Amount" in df.columns:
            daily_turn = df["Amount"] / (df["Close"] * df["Volume"]).replace(0, np.nan)
        else:
            daily_turn = df["Volume"] / df["Volume"].rolling(60, min_periods=20).mean()
        return daily_turn.rolling(self._n).mean()


class AmplitudeFactor(FactorBase):
    """N 日平均振幅 = (High - Low) / Close"""
    def __init__(self, n: int = 20):
        self._n = n
    @property
    def name(self): return f"AMP_{self._n}"
    def compute(self, df):
        daily_amp = (df["High"] - df["Low"]) / df["Close"]
        return daily_amp.rolling(self._n).mean()


# =====================================================================
# 默认因子集合
# =====================================================================
def get_default_factors() -> List[FactorBase]:
    """返回一组常用的 A 股量价因子"""
    return [
        MomentumFactor(5),
        MomentumFactor(10),
        MomentumFactor(20),
        MomentumFactor(60),
        ROCFactor(12),
        VolatilityFactor(20),
        VolatilityFactor(60),
        ATRFactor(14),
        VolumeRatioFactor(5),
        VolumeRatioFactor(20),
        OBVFactor(),
        PriceVolumeCorrelation(10),
        PriceVolumeCorrelation(20),
        RSIFactor(6),
        RSIFactor(14),
        MACDFactor(),
        BIASFactor(5),
        BIASFactor(20),
        TurnoverFactor(20),
        AmplitudeFactor(20),
    ]


# =====================================================================
# 因子引擎：批量计算
# =====================================================================
class FactorEngine:
    """
    批量计算因子。

    用法::

        from factors.base import FactorEngine, get_default_factors
        engine = FactorEngine(get_default_factors())
        result = engine.compute_all(kline_dict)
        # result: Dict[factor_name, DataFrame(index=dates, columns=codes)]
    """

    def __init__(self, factors: List[FactorBase]):
        self.factors = factors

    def compute_all(self, kline_data: Dict[str, pd.DataFrame]) -> Dict[str, pd.DataFrame]:
        """
        批量计算所有因子。

        Args:
            kline_data: tq.get_market_data 返回的字典
                {'Open': DataFrame, 'Close': DataFrame, ...}
                每个 DataFrame: index=日期, columns=股票代码

        Returns:
            Dict[factor_name, DataFrame(index=dates, columns=codes)]
        """
        # 取出需要的字段
        required = {"Open", "High", "Low", "Close", "Volume"}
        available = set(kline_data.keys())
        missing = required - available
        if missing:
            raise ValueError(f"kline_data 缺少必要字段: {missing}")

        codes = kline_data["Close"].columns.tolist()
        dates = kline_data["Close"].index

        results = {}
        for factor in self.factors:
            factor_values = pd.DataFrame(np.nan, index=dates, columns=codes)

            for code in codes:
                # 为每只股票拼装一个小 DataFrame
                single = pd.DataFrame({
                    field: kline_data[field][code]
                    for field in kline_data if field in ("Open", "High", "Low", "Close", "Volume", "Amount")
                }, index=dates)
                single = single.apply(pd.to_numeric, errors="coerce")

                if single["Close"].dropna().empty:
                    continue

                try:
                    val = factor.compute(single)
                    factor_values[code] = val
                except Exception as e:
                    print(f"  ⚠ {factor.name} 计算 {code} 失败: {e}")

            results[factor.name] = factor_values
            print(f"  {factor.name} 完成")

        return results

    def compute_to_panel(self, kline_data: Dict[str, pd.DataFrame]) -> pd.DataFrame:
        """
        计算所有因子并返回长表格 (Panel)。

        Returns:
            DataFrame: columns=[date, code, factor1, factor2, ...]
        """
        factor_dict = self.compute_all(kline_data)

        # stack 成长表
        panels = []
        for fname, df in factor_dict.items():
            stacked = df.stack()
            stacked.name = fname
            panels.append(stacked)

        panel = pd.concat(panels, axis=1)
        panel.index.names = ["date", "code"]
        return panel.reset_index()
