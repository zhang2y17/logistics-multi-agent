"""Pricing kernel.

Money is computed with Decimal and rounded to cents per component before
summing, so an amount is reproducible to the fen. The kernel is deliberately
free of any model call: language models never produce a price here.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from .config import VOLUMETRIC_KG_PER_M3
from .schemas import ChargeBreakdown, FeeTier, Inquiry, RateCard, RateTier

CENT = Decimal("0.01")


def _d(value: float | int) -> Decimal:
    return Decimal(str(value))


def to_cents(amount) -> int:
    value = amount if isinstance(amount, Decimal) else _d(amount)
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENT, rounding=ROUND_HALF_UP)


def chargeable_weight(weight_kg: float, volume_m3: float, volumetric: float = VOLUMETRIC_KG_PER_M3) -> Decimal:
    """Billable weight is the larger of actual weight and volumetric weight."""
    actual = _d(weight_kg)
    volumetric_kg = _d(volume_m3) * _d(volumetric)
    return max(actual, volumetric_kg)


def select_rate_tier(tiers: list[RateTier], chargeable_kg: Decimal) -> RateTier:
    for tier in tiers:
        if chargeable_kg <= _d(tier.upper_kg):
            return tier
    return tiers[-1]


def select_fee_tier(tiers: list[FeeTier], chargeable_kg: Decimal) -> FeeTier | None:
    if not tiers:
        return None
    for tier in tiers:
        if chargeable_kg <= _d(tier.upper_kg):
            return tier
    return tiers[-1]


def compute_quote(card: RateCard, inquiry: Inquiry, volumetric: float = VOLUMETRIC_KG_PER_M3) -> ChargeBreakdown:
    if inquiry.volume_m3 is None:
        raise ValueError("体积未确认，不能出具整票金额")
    if inquiry.pickup is None or inquiry.delivery is None:
        raise ValueError("提货与送货条款未确认，不能出具整票金额")

    chargeable = chargeable_weight(inquiry.weight_kg, inquiry.volume_m3, volumetric)
    tier = select_rate_tier(card.tiers, chargeable)

    linehaul = chargeable * _d(tier.rate_per_kg)
    linehaul = max(linehaul, _d(card.min_charge))
    linehaul_cents = to_cents(linehaul)

    pickup_cents = to_cents(_d(card.pickup_fee)) if inquiry.pickup else 0

    delivery_cents = 0
    if inquiry.delivery:
        fee_tier = select_fee_tier(card.delivery_tiers, chargeable)
        delivery_cents = to_cents(_d(fee_tier.fee)) if fee_tier else 0

    upstairs_cents = 0
    if inquiry.upstairs and inquiry.floor > 0:
        upstairs_cents = to_cents(_d(card.upstairs_fee) * inquiry.floor)

    insurance_cents = 0
    if inquiry.insured and inquiry.declared_value > 0:
        premium = _d(inquiry.declared_value) * _d(card.insurance_rate)
        insurance_cents = to_cents(max(premium, Decimal("5.00")))

    total_cents = linehaul_cents + pickup_cents + delivery_cents + upstairs_cents + insurance_cents

    return ChargeBreakdown(
        chargeable_kg=float(chargeable),
        applied_tier_upper_kg=tier.upper_kg,
        applied_rate_per_kg=float(tier.rate_per_kg),
        linehaul=float(from_cents(linehaul_cents)),
        pickup_fee=float(from_cents(pickup_cents)),
        delivery_fee=float(from_cents(delivery_cents)),
        upstairs_fee=float(from_cents(upstairs_cents)),
        insurance_fee=float(from_cents(insurance_cents)),
        total=float(from_cents(total_cents)),
    )


def explain(card: RateCard, inquiry: Inquiry, breakdown: ChargeBreakdown) -> str:
    parts = [
        f"计费重量 {breakdown.chargeable_kg:.2f} kg",
        f"适用档位 ≤{breakdown.applied_tier_upper_kg} kg",
        f"干线 {breakdown.linehaul:.2f} 元",
    ]
    if breakdown.pickup_fee:
        parts.append(f"提货 {breakdown.pickup_fee:.2f} 元")
    if breakdown.delivery_fee:
        parts.append(f"送货 {breakdown.delivery_fee:.2f} 元")
    if breakdown.upstairs_fee:
        parts.append(f"上楼 {breakdown.upstairs_fee:.2f} 元")
    if breakdown.insurance_fee:
        parts.append(f"保价 {breakdown.insurance_fee:.2f} 元")
    parts.append(f"合计 {breakdown.total:.2f} 元")
    return "，".join(parts) + f"（{card.row_ref()}）"
