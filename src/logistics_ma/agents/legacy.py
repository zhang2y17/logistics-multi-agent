"""Legacy single-agent baseline.

This reproduces the behaviour of the six-node single-agent workflow that the
multi-agent system replaces, so that every metric has a same-data baseline.
Its three known weaknesses are deliberate and documented:

1. it reads the first contract on a lane and ignores the effective date
2. it prices with the base band and ignores volumetric weight
3. it has no warehouse or supply module, so those tasks pass through unchecked

It is kept in the repository only as an evaluation control. Nothing in
production calls it.
"""

from __future__ import annotations

from ..pricing import to_cents
from ..schemas import BlockReason, Decision


def _fee_band(tiers: list[dict], weight: float) -> dict:
    for tier in sorted(tiers, key=lambda t: t["upper_kg"]):
        if weight <= tier["upper_kg"]:
            return tier
    return sorted(tiers, key=lambda t: t["upper_kg"])[-1]


def legacy_quote(graph_kg, inquiry: dict) -> dict:
    cards = graph_kg.all_contracts_for_lane(inquiry["origin"], inquiry["destination"])
    if not cards:
        return {
            "decision": Decision.BLOCK.value,
            "block_reason": BlockReason.NO_LANE.value,
            "warnings": ["未找到线路运价"],
            "evidence": [],
        }
    if inquiry.get("pickup") is None and inquiry.get("delivery") is None:
        return {
            "decision": Decision.BLOCK.value,
            "block_reason": BlockReason.CLAUSE_MISSING.value,
            "warnings": ["提送货条款缺失"],
            "evidence": [],
        }

    card = cards[0]
    weight = float(inquiry["weight_kg"])
    rate = float(card["tiers"][0]["rate_per_kg"])
    linehaul = max(weight * rate, float(card["min_charge"]))
    linehaul_cents = to_cents(linehaul)

    pickup_cents = to_cents(float(card["pickup_fee"])) if inquiry.get("pickup") else 0

    delivery_cents = 0
    if inquiry.get("delivery"):
        band = _fee_band(card["delivery_tiers"], weight)
        delivery_cents = to_cents(float(band["fee"]))

    upstairs_cents = 0
    if inquiry.get("upstairs") and int(inquiry.get("floor", 0)) > 0:
        upstairs_cents = to_cents(float(card["upstairs_fee"]) * int(inquiry["floor"]))

    insurance_cents = 0
    if inquiry.get("insured") and float(inquiry.get("declared_value", 0)) > 0:
        premium = float(inquiry["declared_value"]) * float(card["insurance_rate"])
        insurance_cents = to_cents(max(premium, 5.0))

    total_cents = linehaul_cents + pickup_cents + delivery_cents + upstairs_cents + insurance_cents

    return {
        "decision": Decision.ISSUE.value,
        "block_reason": BlockReason.NONE.value,
        "carrier_id": card["carrier_id"],
        "contract_id": card["contract_id"],
        "contract_version": card["version"],
        "lane_id": card["lane_id"],
        "total_cents": total_cents,
        "transit_days": card["transit_days"],
        "warnings": [],
        "evidence": [
            f"合同 {card['contract_id']} v{card['version']}",
            f"线路 {card['lane_id']}",
            f"时效 {card['transit_days']} 天",
        ],
    }


def run_legacy(graph_kg, request: dict) -> dict:
    request_id = request.get("request_id", "unknown")
    if isinstance(request.get("inquiry"), dict):
        quote = legacy_quote(graph_kg, request["inquiry"])
        return {
            "request_id": request_id,
            "intent": "quote",
            "decision": quote["decision"],
            "block_reason": quote["block_reason"],
            "quote": quote,
            "warehouse": None,
            "supply": None,
            "trace": [],
            "evidence": list(quote.get("evidence", [])),
            "warnings": list(quote.get("warnings", [])),
        }

    task = request.get("task", {})
    if "warehouse_id" in task:
        return {
            "request_id": request_id, "intent": "warehouse", "decision": Decision.ISSUE.value,
            "block_reason": BlockReason.NONE.value, "quote": None, "supply": None,
            "warehouse": {"task_id": task.get("task_id"), "decision": Decision.ISSUE.value,
                          "block_reason": BlockReason.NONE.value, "bin_id": None,
                          "allocated_qty": task.get("qty", 0), "warnings": [], "evidence": []},
            "trace": [], "evidence": [], "warnings": [],
        }

    return {
        "request_id": request_id, "intent": "supply", "decision": Decision.ISSUE.value,
        "block_reason": BlockReason.NONE.value, "quote": None, "warehouse": None,
        "supply": {"task_id": task.get("task_id"), "decision": Decision.ISSUE.value,
                   "block_reason": BlockReason.NONE.value, "carrier_id": None,
                   "remaining_capacity_kg": None, "warnings": [], "evidence": []},
        "trace": [], "evidence": [], "warnings": [],
    }
