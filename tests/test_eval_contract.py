import json

import pytest

from logistics_ma.config import EVAL_DIR
from logistics_ma.reference import reference_total_cents


@pytest.mark.parametrize(("filename", "size"), [
    ("quote_cases", 800), ("exception_cases", 512), ("exception_controls", 112), ("evidence_cases", 800),
])
def test_frozen_case_ids(filename, size):
    with (EVAL_DIR / f"{filename}.jsonl").open(encoding="utf-8") as stream:
        cases = [json.loads(line) for line in stream]
    assert len(cases) == len({case["case_id"] for case in cases}) == size


def test_frozen_quote_truth():
    with (EVAL_DIR / "quote_cases.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            case = json.loads(line)
            inquiry = case["inquiry"]
            fields = ("weight_kg", "volume_m3", "pickup", "delivery", "upstairs", "floor", "insured", "declared_value")
            assert reference_total_cents(case["rate_row"], **{k: inquiry[k] for k in fields}) == case["expected_total_cents"]
