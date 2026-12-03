import json
from decimal import Decimal

import pytest

from logistics_ma.config import EVAL_DIR
from logistics_ma.pricing import chargeable_weight, compute_quote, to_cents
from logistics_ma.schemas import Inquiry, RateCard


@pytest.mark.parametrize(("weight", "volume", "charged"), [(250, 1, "250"), (249, 1, "250"), (251, 1, "251")])
def test_volumetric_boundary(weight, volume, charged):
    assert chargeable_weight(weight, volume) == Decimal(charged)


@pytest.mark.parametrize(("kg", "tier"), [(100, 100), (100.01, 300), (300, 300), (300.01, 1000)])
def test_tier_and_insurance_minimum(kg, tier):
    with (EVAL_DIR / "quote_cases.jsonl").open(encoding="utf-8") as stream:
        case = json.loads(next(stream))
    inquiry = Inquiry.model_validate(dict(case["inquiry"], weight_kg=kg, volume_m3=0, insured=True, declared_value=1))
    result = compute_quote(RateCard.model_validate(case["rate_row"]), inquiry)
    assert result.applied_tier_upper_kg == tier
    assert result.insurance_fee == 5


def test_round_half_cent_up():
    assert to_cents("1.005") == 101
