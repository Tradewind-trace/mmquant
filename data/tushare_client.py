# -*- coding: utf-8 -*-
"""Tushare 客户端封装。"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Dict

import tushare as ts


_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_TOKEN_FILE = _ROOT / ".tushare_token"


def _read_local_token() -> str:
    token_file = Path(os.environ.get("TUSHARE_TOKEN_FILE", str(_DEFAULT_TOKEN_FILE)))
    if token_file.exists():
        return token_file.read_text(encoding="utf-8").strip()
    return ""


def get_tushare_token() -> str:
    return os.environ.get("TUSHARE_TOKEN", "").strip() or _read_local_token()


def has_tushare_token() -> bool:
    return bool(get_tushare_token())


@lru_cache(maxsize=1)
def get_tushare_pro():
    token = get_tushare_token()
    if not token:
        raise RuntimeError("未配置 Tushare Token。请设置环境变量 TUSHARE_TOKEN 或在项目根目录放置 .tushare_token 文件")
    ts.set_token(token)
    return ts.pro_api(token)


def get_tushare_status() -> Dict[str, str | bool]:
    token_file = Path(os.environ.get("TUSHARE_TOKEN_FILE", str(_DEFAULT_TOKEN_FILE)))
    return {
        "available": has_tushare_token(),
        "token_file": str(token_file),
        "token_env": "TUSHARE_TOKEN" if os.environ.get("TUSHARE_TOKEN") else "",
    }