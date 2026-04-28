# -*- coding: utf-8 -*-
"""回测费用模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FeeModel:
    commission_rate: float = 0.0003
    stamp_tax_rate: float = 0.0005
    transfer_fee_rate: float = 0.0001
    min_commission: float = 5.0


def calc_fees(price: float, amount: int, fee_model: FeeModel, is_sell: bool) -> dict:
    """计算 A 股完整交易费用。"""
    turnover = price * amount
    commission = max(turnover * fee_model.commission_rate, fee_model.min_commission)
    stamp_tax = turnover * fee_model.stamp_tax_rate if is_sell else 0.0
    transfer_fee = turnover * fee_model.transfer_fee_rate
    return {
        "commission": round(commission, 2),
        "stamp_tax": round(stamp_tax, 2),
        "transfer_fee": round(transfer_fee, 2),
        "total": round(commission + stamp_tax + transfer_fee, 2),
    }