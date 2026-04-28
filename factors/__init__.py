# -*- coding: utf-8 -*-
"""因子研究模块（QLib 框架）"""
from factors.base import (
    FactorBase,
    FactorEngine,
    get_default_factors,
)
from factors.evaluator import FactorEvaluator
from factors.data_converter import TdxToQlibConverter
