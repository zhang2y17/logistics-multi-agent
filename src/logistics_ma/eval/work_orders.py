"""Generate independent, joinable planning records for the synthetic shifts."""

from ..reference import reference_total_cents, reference_work_reason

ENTITIES = (
    "work_orders",
    "purchase_orders",
    "inventory_holds",
    "production_plans",
    "picking_routes",
    "replenishments",
    "cycle_counts",
    "devices",
    "drafts",
)


def make_orders(rng, warehouses, lanes, cards, inventory, skus, capacity):
    facts = {name: [] for name in ENTITIES}
    cases, controls = [], []
    weights = {s["sku_id"]: s for s in skus}
    inventory_pool = [
        r
        for r in inventory
        if r["qty"] >= 20 and weights[r["sku_id"]]["unit_weight_kg"] < 15
    ]
    cities = {w["warehouse_id"]: w["city"] for w in warehouses}
    lane_map = {l["lane_id"]: l for l in lanes}
    capacity_index = {(c["carrier_id"], c["date"]): c for c in capacity}
    day = "2026-12-05"
    for i in range(288):
        situation = i % 9
        inv = rng.choice(inventory_pool)
        wh, sku = inv["warehouse_id"], inv["sku_id"]
        card = rng.choice(
            [
                c
                for c in cards
                if lane_map[c["lane_id"]]["origin"] == cities[wh]
                and c["effective_from"] <= day <= c["effective_to"]
                and capacity_index[c["carrier_id"], day]["capacity_kg"]
                - capacity_index[c["carrier_id"], day]["used_kg"]
                >= 600
            ]
        )
        number = f"WK{i+1:04d}"
        net = rng.randint(4, 10)
        gap = rng.randint(2, 8)
        demand = net + gap
        route = lane_map[card["lane_id"]]
        inquiry = dict(
            inquiry_id=number,
            origin=route["origin"],
            destination=route["destination"],
            pieces=demand,
            weight_kg=round(weights[sku]["unit_weight_kg"] * demand, 2),
            volume_m3=round(weights[sku]["unit_volume_m3"] * demand, 4),
            pickup=False,
            delivery=True,
            quote_date=day,
        )
        # Independent cheapest applicable contract, including the normal deterministic tie-break.
        valid = [
            c
            for c in cards
            if c["lane_id"] == card["lane_id"]
            and c["effective_from"] <= day <= c["effective_to"]
        ]
        prices = [
            (
                reference_total_cents(
                    c, inquiry["weight_kg"], inquiry["volume_m3"], False, True
                ),
                c["contract_id"],
            )
            for c in valid
        ]
        amount, contract = min(prices)
        operation = (
            "forecast",
            "forecast",
            "forecast",
            "pick",
            "replenish",
            "count",
            "dispatch",
            "review",
            "forecast",
        )[situation]
        h = rng.randint(8, 15)
        rows = {
            "work_orders": dict(
                operation=operation,
                warehouse_id=wh,
                sku_id=sku,
                bin_id=inv["bin_id"],
                lane_id=card["lane_id"],
                carrier_id=card["carrier_id"],
                ship_date=day,
                from_hour=h,
                to_hour=h + 1,
                forecast_before=net,
                demand_qty=demand,
                inquiry=inquiry,
            ),
            "purchase_orders": dict(
                supplier_available=gap - 1 if situation == 0 else gap + 3
            ),
            "inventory_holds": dict(
                reserved_qty=inv["qty"] - net, frozen=situation == 1
            ),
            "production_plans": dict(
                shift_capacity=gap, committed_qty=1 if situation == 2 else 0
            ),
            "picking_routes": dict(
                source_bin=inv["bin_id"], path_open=situation != 3, requested_qty=net
            ),
            "replenishments": dict(
                target_qty=demand,
                pick_face_qty=net,
                reserve_qty=gap - 1 if situation == 4 else gap,
            ),
            "cycle_counts": dict(
                observed_qty=inv["qty"] + (4 if situation == 5 else 0), tolerance=1
            ),
            "devices": dict(
                resources=[
                    dict(
                        kind=kind,
                        resource_id=f"{wh}-{kind}-01",
                        bookings=(
                            [[h, h + 1]]
                            if kind == "AGV" and situation == 6
                            else [[h - 1, h]]
                        ),
                    )
                    for kind in ("operator", "forklift", "AGV")
                ]
            ),
            "drafts": dict(
                contract_id=contract,
                total_cents=amount + (100 if situation == 7 else 0),
            ),
        }
        for name, row in rows.items():
            facts[name].append(dict(job_id=number, **row))
        reason = reference_work_reason(rows, inv["qty"], amount)
        case = dict(
            case_id=number,
            domain=operation,
            payload={"task": {"job_id": number, "operation": operation}},
        )
        if reason:
            cases.append(dict(case, kind=reason, expect_block_reason=reason))
        else:
            controls.append(case)
    return facts, cases, controls
