"""Independent reference calculator used as the evaluation ground truth.

This module deliberately shares no code with :mod:`logistics_ma.pricing`.
It reads plain dictionaries, works with exact rational arithmetic and rounds
with integer math, so a shared bug cannot hide behind a shared helper.

Rule being implemented (identical business semantics, different mechanics):

1. billable weight = max(actual kg, volume m3 x volumetric factor)
2. pick the first weight band whose upper bound covers billable weight
3. line haul = max(billable weight x band rate, minimum charge)
4. delivery fee comes from the flat-fee band table
5. upstairs fee = per-floor fee x floor count
6. insurance = max(declared value x rate, 5 yuan) when insured
7. each component is rounded to the fen first, then summed
"""

from __future__ import annotations

from fractions import Fraction


def _frac(value) -> Fraction:
    return Fraction(str(value))


def _round_to_cents(amount: Fraction) -> int:
    """Half-up rounding of a positive amount expressed in yuan."""
    shifted = amount * 100 + Fraction(1, 2)
    return shifted.numerator // shifted.denominator


def _pick_band(bands: list[dict], weight: Fraction, key: str) -> dict:
    ordered = sorted(bands, key=lambda item: item["upper_kg"])
    for band in ordered:
        if weight <= _frac(band["upper_kg"]):
            return band
    return ordered[-1]


def reference_total_cents(
    row: dict,
    weight_kg,
    volume_m3,
    pickup: bool,
    delivery: bool,
    upstairs: bool = False,
    floor: int = 0,
    insured: bool = False,
    declared_value=0,
    volumetric: float = 250.0,
) -> int:
    actual = _frac(weight_kg)
    volume_weight = _frac(volume_m3) * _frac(volumetric)
    billable = actual if actual >= volume_weight else volume_weight

    band = _pick_band(row["tiers"], billable, "rate_per_kg")
    linehaul = billable * _frac(band["rate_per_kg"])
    minimum = _frac(row["min_charge"])
    if linehaul < minimum:
        linehaul = minimum

    parts = [_round_to_cents(linehaul)]

    parts.append(_round_to_cents(_frac(row["pickup_fee"])) if pickup else 0)

    if delivery:
        fee_band = _pick_band(row["delivery_tiers"], billable, "fee")
        parts.append(_round_to_cents(_frac(fee_band["fee"])))
    else:
        parts.append(0)

    if upstairs and floor > 0:
        parts.append(_round_to_cents(_frac(row["upstairs_fee"]) * floor))
    else:
        parts.append(0)

    if insured and _frac(declared_value) > 0:
        premium = _frac(declared_value) * _frac(row["insurance_rate"])
        floor_premium = _frac("5.00")
        parts.append(_round_to_cents(premium if premium > floor_premium else floor_premium))
    else:
        parts.append(0)

    return sum(parts)


def reference_chargeable_kg(weight_kg, volume_m3, volumetric: float = 250.0) -> Fraction:
    actual = _frac(weight_kg)
    volume_weight = _frac(volume_m3) * _frac(volumetric)
    return actual if actual >= volume_weight else volume_weight


def reference_work_reason(rows, on_hand, expected_amount):
    """Fixture oracle. Only source quantities and independent contract totals are used."""
    order = rows["work_orders"]
    op = order["operation"]
    hold = rows["inventory_holds"]
    shortage = max(0, order["demand_qty"] - (on_hand - hold["reserved_qty"]))
    if op == "forecast":
        if hold["frozen"]:
            return "INVENTORY_FROZEN"
        if rows["purchase_orders"]["supplier_available"] < shortage:
            return "PURCHASE_GAP"
        plan = rows["production_plans"]
        if plan["shift_capacity"] - plan["committed_qty"] < shortage:
            return "PRODUCTION_CONFLICT"
    if op == "pick" and not rows["picking_routes"]["path_open"]:
        return "PICK_PATH_BLOCKED"
    replen = rows["replenishments"]
    if op == "replenish" and replen["reserve_qty"] + replen["pick_face_qty"] < replen["target_qty"]:
        return "REPLENISH_SHORT"
    count = rows["cycle_counts"]
    if op == "count" and abs(count["observed_qty"] - on_hand) > count["tolerance"]:
        return "COUNT_VARIANCE"
    if op == "dispatch":
        for resource in rows["devices"]["resources"]:
            if any(a < order["to_hour"] and b > order["from_hour"] for a,b in resource["bookings"]):
                return "DEVICE_CONFLICT"
    if op == "review" and rows["drafts"]["total_cents"] != expected_amount:
        return "REVIEW_REJECTED"
    return None


def reference_decision(payload, lanes, cards, warehouses, skus, inventory, capacity, jobs):
    """Classify synthetic facts independently; no production graph, schemas, SQL or pricing imports."""
    task=payload.get("task",{})
    if "job_id" in task:
        rows=jobs[task["job_id"]]
        order=rows["work_orders"]
        stock=inventory[order["warehouse_id"],order["sku_id"]]
        inquiry=order["inquiry"]
        eligible=[c for c in cards[order["lane_id"]] if c["effective_from"]<=order["ship_date"]<=c["effective_to"]]
        total=min(reference_total_cents(c,inquiry["weight_kg"],inquiry["volume_m3"],False,True) for c in eligible)
        return reference_work_reason(rows,stock,total)
    if "inquiry" in payload:
        i=payload["inquiry"]
        if i["volume_m3"] is None:
            return "TIER_AMBIGUOUS"
        if i["pickup"] is None or i["delivery"] is None:
            return "CLAUSE_MISSING"
        rates=cards.get(lanes.get((i["origin"],i["destination"])),[])
        if not rates:
            return "NO_LANE"
        if not any(c["effective_from"]<=i["quote_date"]<=c["effective_to"] for c in rates):
            return "RATE_EXPIRED"
    elif "warehouse_id" in task:
        wh=warehouses[task["warehouse_id"]]
        if task["direction"]=="inbound":
            space=max(_frac(b["capacity_m3"])-_frac(b["used_m3"]) for b in wh["bins"])
            if task["qty"]*_frac(skus[task["sku_id"]]["unit_volume_m3"])>space:
                return "BIN_UNAVAILABLE"
        else:
            hour=task.get("required_before_hour")
            if hour is not None and hour<wh["cutoff_hour"]:
                return "CUTOFF_MISSED"
            if inventory.get((task["warehouse_id"],task["sku_id"]),0)<task["qty"]:
                return "STOCK_SHORT"
    else:
        day=task["ship_date"]
        eligible={c["carrier_id"] for c in cards.get(task["lane_id"],[])
                  if c["effective_from"]<=day<=c["effective_to"]}
        if task.get("carrier_id"):
            eligible &= {task["carrier_id"]}
        if not eligible:
            return "NO_LANE"
        if max(capacity.get((c,day),0) for c in eligible)<task["weight_kg"]:
            return "CAPACITY_SHORT"
    return None
