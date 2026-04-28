# -*- coding: utf-8 -*-
"""统一的数据补库入口。当前项目只维护 Tushare -> MySQL 主线。"""

from typing import Dict

from data.db import ensure_market_sync_tables
from data.tushare_sync import sync_tushare_data

SUPPORTED_TARGETS = {"all", "kline", "basic", "financial", "share"}
SUPPORTED_SOURCES = {"", "auto", "tushare"}


def sync_market_data(
    target: str = "all",
    start_date: str = "20200101",
    end_date: str = "",
    limit: int = 0,
    source: str = "tushare",
) -> Dict[str, int]:
    ensure_market_sync_tables()

    normalized_target = (target or "all").lower()
    if normalized_target not in SUPPORTED_TARGETS:
        supported = ", ".join(sorted(SUPPORTED_TARGETS))
        raise ValueError(f"不支持的补库目标: {target}。当前仅支持: {supported}")

    normalized_source = (source or "tushare").lower()
    if normalized_source not in SUPPORTED_SOURCES:
        raise ValueError("当前项目只支持 Tushare 数据源")

    return sync_tushare_data(
        target=normalized_target,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
    )


def sync_tdx_data(
    target: str = "all",
    start_date: str = "20200101",
    end_date: str = "",
    limit: int = 0,
    source: str = "tushare",
) -> Dict[str, int]:
    """兼容旧调用名，内部统一转到 Tushare 主线。"""
    return sync_market_data(
        target=target,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        source=source,
    )
