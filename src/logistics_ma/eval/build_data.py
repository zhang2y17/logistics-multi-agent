"""Deterministic builder for the business dataset and the evaluation sets.

Everything here is generated from one frozen seed. The dataset models a
regional LTL and warehousing operator based in Xi'an: ten Shaanxi cities plus
twelve out-of-province destinations, three warehouses, thirty-six carriers.

The data is synthetic by construction and is labelled as such everywhere.
No real customer, carrier or order is represented.
"""

from __future__ import annotations

import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from ..config import (
    DATA_SEED,
    EVIDENCE_QUOTE_COUNT,
    EVIDENCE_SUPPLY_COUNT,
    EVIDENCE_WAREHOUSE_COUNT,
    EXCEPTION_CASE_COUNT,
    EXCEPTION_CONTROL_COUNT,
    GENERATED_DIR,
    EVAL_DIR,
    QUOTE_CASE_COUNT,
)
from ..reference import reference_total_cents

VOLUMETRIC = 250.0

CITY_TABLE = [
    ("西安", "关中", 34.3416, 108.9398),
    ("咸阳", "关中", 34.3299, 108.7088),
    ("宝鸡", "关中", 34.3619, 107.2373),
    ("渭南", "关中", 34.4994, 109.5098),
    ("铜川", "关中", 34.8967, 108.9450),
    ("榆林", "陕北", 38.2853, 109.7346),
    ("延安", "陕北", 36.5853, 109.4899),
    ("汉中", "陕南", 33.0676, 107.0238),
    ("安康", "陕南", 32.6849, 109.0294),
    ("商洛", "陕南", 33.8680, 109.9403),
    ("兰州", "省外", 36.0611, 103.8343),
    ("银川", "省外", 38.4872, 106.2309),
    ("太原", "省外", 37.8706, 112.5489),
    ("郑州", "省外", 34.7466, 113.6254),
    ("成都", "省外", 30.5728, 104.0668),
    ("重庆", "省外", 29.5630, 106.5516),
    ("天水", "省外", 34.5809, 105.7249),
    ("平凉", "省外", 35.5428, 106.6847),
    ("庆阳", "省外", 35.7090, 107.6427),
    ("运城", "省外", 35.0262, 111.0039),
    ("临汾", "省外", 36.0880, 111.5190),
    ("广元", "省外", 32.4357, 105.8436),
]

CARRIER_PREFIX = ["秦川", "渭水", "关中", "陕北", "陕南", "长安", "陈仓", "雍城", "汉江", "榆溪", "延河", "商山"]
CARRIER_SUFFIX = ["联运", "速运", "物流", "货运", "专线", "供应链"]

SKU_CATEGORY = ["食品", "日化", "建材", "汽配", "农资", "家电"]
SKU_NOUN = ["面粉", "食用油", "洗衣液", "瓷砖", "轴承", "化肥", "电饭煲", "纸箱", "饮料", "饲料"]

WAREHOUSES = [
    ("WH-XA", "西安国际港务区一号仓", "西安", 18, 17),
    ("WH-XY", "咸阳秦都仓", "咸阳", 10, 16),
    ("WH-HZ", "汉中示范仓", "汉中", 8, 16),
    ("WH-YL", "榆林示范仓", "榆林", 8, 16),
    ("WH-BJ", "宝鸡陈仓仓", "宝鸡", 8, 15),
]

QUOTE_DATES = [date(2026, 11, 2) + timedelta(days=i) for i in range(45)]


def haversine(a: tuple[float, float], b: tuple[float, float]) -> int:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return int(round(2 * 6371 * math.asin(math.sqrt(h))))


def _iso(d: date) -> str:
    return d.isoformat()


def build_cities() -> list[dict]:
    return [
        {"name": name, "region": region, "lat": lat, "lon": lon}
        for name, region, lat, lon in CITY_TABLE
    ]


def build_lanes(cities: list[dict], rng: random.Random) -> list[dict]:
    coord = {c["name"]: (c["lat"], c["lon"]) for c in cities}
    region = {c["name"]: c["region"] for c in cities}
    pairs = [(o, d) for o in coord for d in coord if o != d]
    rng.shuffle(pairs)
    pairs = pairs[:420]
    pairs.sort(key=lambda p: (p[0], p[1]))
    lanes = []
    for idx, (origin, destination) in enumerate(pairs, start=1):
        lanes.append({
            "lane_id": f"L{idx:04d}",
            "origin": origin,
            "destination": destination,
            "distance_km": haversine(coord[origin], coord[destination]),
            "region": region[origin],
        })
    return lanes


def build_carriers(rng: random.Random) -> list[dict]:
    names: list[str] = []
    for prefix in CARRIER_PREFIX:
        for suffix in CARRIER_SUFFIX:
            names.append(prefix + suffix)
    rng.shuffle(names)
    names = names[:60]
    carriers = []
    for idx, name in enumerate(names, start=1):
        if idx <= 18:
            kind = "专线"
        elif idx <= 30:
            kind = "区域零担"
        else:
            kind = "仓配一体"
        carriers.append({
            "carrier_id": f"C{idx:03d}",
            "name": name,
            "kind": kind,
            "daily_capacity_kg": rng.randrange(8000, 46000, 1000),
            "on_time_rate": round(rng.uniform(0.86, 0.99), 3),
        })
    return carriers


def _tiers(rng: random.Random) -> list[dict]:
    multipliers = [1.0, rng.uniform(0.94, 0.96), rng.uniform(0.86, 0.89), rng.uniform(0.80, 0.83)]
    return [
        {"upper_kg": 100, "rate_per_kg": 0.0},
        {"upper_kg": 300, "rate_per_kg": 0.0},
        {"upper_kg": 1000, "rate_per_kg": 0.0},
        {"upper_kg": 99999, "rate_per_kg": 0.0},
    ], multipliers


def build_rate_cards(lanes: list[dict], carriers: list[dict], rng: random.Random) -> tuple[list[dict], list[str], list[str]]:
    no_card_lanes = [lane["lane_id"] for lane in lanes[:12]]
    expired_only_lanes = [lane["lane_id"] for lane in lanes[12:24]]
    valid_lanes = [lane["lane_id"] for lane in lanes[24:]]

    cards: list[dict] = []
    contract_seq = 1

    def make_card(lane: dict, carrier: dict, version: int, start: date, end: date) -> dict:
        nonlocal contract_seq
        base = 0.00036 * lane["distance_km"] + rng.uniform(0.12, 0.30)
        base = max(0.55, min(1.95, base))
        tier_rows, multipliers = _tiers(rng)
        for row, mult in zip(tier_rows, multipliers):
            row["rate_per_kg"] = round(base * mult, 4)
        delivery = [
            {"upper_kg": 100, "fee": rng.randrange(50, 80, 5)},
            {"upper_kg": 300, "fee": rng.randrange(105, 155, 5)},
            {"upper_kg": 1000, "fee": rng.randrange(180, 265, 5)},
            {"upper_kg": 99999, "fee": rng.randrange(290, 430, 10)},
        ]
        transit = max(1, min(9, int(round(lane["distance_km"] / 260)) + 1))
        card = {
            "contract_id": f"CT{contract_seq:06d}",
            "version": version,
            "lane_id": lane["lane_id"],
            "carrier_id": carrier["carrier_id"],
            "effective_from": _iso(start),
            "effective_to": _iso(end),
            "heavy_rate_per_kg": round(base, 4),
            "light_rate_per_m3": round(base * rng.uniform(280, 360), 2),
            "min_charge": float(rng.randrange(45, 165, 5)),
            "tiers": tier_rows,
            "pickup_fee": float(rng.randrange(0, 65, 5)),
            "delivery_tiers": delivery,
            "upstairs_fee": float(rng.randrange(15, 40, 5)),
            "insurance_rate": round(rng.uniform(0.002, 0.004), 5),
            "transit_days": transit,
            "cutoff_hour": rng.choice([14, 15, 16, 17, 18]),
        }
        contract_seq += 1
        return card

    lane_by_id = {lane["lane_id"]: lane for lane in lanes}

    for lane_id in expired_only_lanes:
        lane = lane_by_id[lane_id]
        carrier = carriers[rng.randrange(len(carriers))]
        cards.append(make_card(lane, carrier, 1, date(2026, 1, 1), date(2026, 6, 30)))

    for lane_id in valid_lanes:
        lane = lane_by_id[lane_id]
        picks = rng.sample(carriers, rng.randint(3, 5))
        for carrier in picks:
            version = rng.randint(1, 3)
            cards.append(make_card(lane, carrier, version, date(2026, 7, 1), date(2027, 6, 30)))

    return cards, no_card_lanes, expired_only_lanes


def build_warehouses(rng: random.Random) -> list[dict]:
    warehouses = []
    for warehouse_id, name, city, dock_slots, cutoff_hour in WAREHOUSES:
        bins = []
        plan = [("重型货架", 16, 12.0), ("轻型货架", 16, 20.0), ("地堆", 8, 30.0)]
        seq = 1
        for bin_type, count, capacity in plan:
            for _ in range(count):
                bins.append({
                    "warehouse_id": warehouse_id,
                    "bin_id": f"{warehouse_id}-{bin_type[0]}{seq:02d}",
                    "bin_type": bin_type,
                    "capacity_m3": capacity,
                    "used_m3": round(rng.uniform(0.0, capacity * 0.82), 3),
                })
                seq += 1
        warehouses.append({
            "warehouse_id": warehouse_id,
            "name": name,
            "city": city,
            "dock_slots": dock_slots,
            "cutoff_hour": cutoff_hour,
            "bins": bins,
        })
    return warehouses


def build_skus(rng: random.Random) -> list[dict]:
    skus = []
    for idx in range(1, 301):
        category = SKU_CATEGORY[(idx - 1) % len(SKU_CATEGORY)]
        noun = SKU_NOUN[(idx - 1) % len(SKU_NOUN)]
        weight = round(rng.uniform(2, 80), 2)
        volume = round(rng.uniform(0.004, 0.55), 4)
        skus.append({
            "sku_id": f"SKU{idx:04d}",
            "name": f"{noun}{idx:03d}",
            "unit_weight_kg": weight,
            "unit_volume_m3": volume,
            "category": category,
        })
    return skus


def build_inventory(warehouses: list[dict], skus: list[dict], rng: random.Random) -> list[dict]:
    rows = []
    for warehouse in warehouses:
        by_type = {}
        for b in warehouse["bins"]:
            by_type.setdefault(b["bin_type"], []).append(b)
        for sku in skus:
            if rng.random() < 0.12:
                continue
            if sku["unit_weight_kg"] >= 25:
                bin_type = "重型货架"
            elif sku["unit_weight_kg"] >= 8:
                bin_type = "轻型货架"
            else:
                bin_type = "地堆"
            chosen = rng.choice(by_type[bin_type])
            rows.append({
                "warehouse_id": warehouse["warehouse_id"],
                "sku_id": sku["sku_id"],
                "bin_id": chosen["bin_id"],
                "qty": rng.randrange(0, 520, 5),
            })
    return rows


def build_capacity(carriers: list[dict], rng: random.Random) -> list[dict]:
    rows = []
    for carrier in carriers:
        for d in QUOTE_DATES:
            used = int(carrier["daily_capacity_kg"] * rng.uniform(0.15, 0.95))
            rows.append({
                "carrier_id": carrier["carrier_id"],
                "date": _iso(d),
                "capacity_kg": carrier["daily_capacity_kg"],
                "used_kg": used,
            })
    return rows


def _sample_weight_volume(rng: random.Random) -> tuple[float, float]:
    weight = math.exp(rng.uniform(math.log(5), math.log(3000)))
    density = math.exp(rng.uniform(math.log(90), math.log(420)))
    volume = weight / density
    return round(weight, 2), round(volume, 4)


def _valid_lane_pool(lanes: list[dict], cards: list[dict], valid_lanes: list[str]) -> dict[str, list[dict]]:
    by_lane: dict[str, list[dict]] = {}
    for card in cards:
        by_lane.setdefault(card["lane_id"], []).append(card)
    return {lane_id: by_lane[lane_id] for lane_id in valid_lanes if lane_id in by_lane}


def _make_quote_payload(rng: random.Random, lane: dict, cards: list[dict], quote_date: date, idx: int):
    weight, volume = _sample_weight_volume(rng)
    pickup = rng.random() < 0.62
    delivery = rng.random() < 0.7
    upstairs = delivery and rng.random() < 0.18
    floor = rng.randint(1, 6) if upstairs else 0
    insured = rng.random() < 0.25
    declared = round(rng.uniform(2000, 60000), 2) if insured else 0.0
    pieces = rng.randint(1, 40)
    preferred = rng.choice(["cost", "transit", "none"])
    inquiry = {
        "inquiry_id": f"Q{idx:05d}",
        "origin": lane["origin"],
        "destination": lane["destination"],
        "weight_kg": weight,
        "volume_m3": volume,
        "pieces": pieces,
        "pickup": pickup,
        "delivery": delivery,
        "upstairs": upstairs,
        "floor": floor,
        "insured": insured,
        "declared_value": declared,
        "quote_date": _iso(quote_date),
        "preferred": preferred,
    }

    best_key = None
    best_card = None
    best_total = None
    for card in cards:
        total = reference_total_cents(
            card, weight, volume, pickup, delivery, upstairs, floor, insured, declared, VOLUMETRIC
        )
        if preferred == "transit":
            key = (card["transit_days"], total, card["contract_id"])
        else:
            key = (total, card["contract_id"])
        if best_key is None or key < best_key:
            best_key, best_card, best_total = key, card, total
    return inquiry, best_card, best_total


def build_quote_cases(lanes: list[dict], cards: list[dict], valid_lanes: list[str], rng: random.Random) -> list[dict]:
    pool = _valid_lane_pool(lanes, cards, valid_lanes)
    lane_by_id = {lane["lane_id"]: lane for lane in lanes}
    pool_ids = sorted(pool)
    cases = []
    for idx in range(1, QUOTE_CASE_COUNT + 1):
        lane_id = pool_ids[(idx * 7) % len(pool_ids)]
        lane = lane_by_id[lane_id]
        quote_date = rng.choice(QUOTE_DATES)
        inquiry, card, expected = _make_quote_payload(rng, lane, pool[lane_id], quote_date, idx)
        cases.append({
            "case_id": f"QC{idx:05d}",
            "inquiry": inquiry,
            "expected_total_cents": expected,
            "expected_contract_id": card["contract_id"],
            "expected_version": card["version"],
            "rate_row": card,
        })
    return cases


def build_evidence_quote_cases(lanes, cards, valid_lanes, rng) -> list[dict]:
    pool = _valid_lane_pool(lanes, cards, valid_lanes)
    lane_by_id = {lane["lane_id"]: lane for lane in lanes}
    pool_ids = sorted(pool)
    cases = []
    for idx in range(1, EVIDENCE_QUOTE_COUNT + 1):
        lane_id = pool_ids[(idx * 11) % len(pool_ids)]
        lane = lane_by_id[lane_id]
        quote_date = rng.choice(QUOTE_DATES)
        inquiry, card, expected = _make_quote_payload(rng, lane, pool[lane_id], quote_date, 5000 + idx)
        cases.append({
            "case_id": f"EQ{idx:05d}",
            "domain": "quote",
            "inquiry": inquiry,
            "expected_total_cents": expected,
            "expected_contract_id": card["contract_id"],
            "expected_version": card["version"],
            "rate_row": card,
            "required_refs": [
                f"合同 {card['contract_id']} v{card['version']}",
                f"线路 {card['lane_id']}",
                f"时效 {card['transit_days']} 天",
            ],
            "ref_prefixes": ["合同", "线路", "时效"],
        })
    return cases


def build_evidence_warehouse_cases(warehouses, skus, inventory, rng) -> list[dict]:
    inv_by_key = {(row["warehouse_id"], row["sku_id"]): row for row in inventory}
    keys = sorted(k for k, row in inv_by_key.items() if row["qty"] >= 20)
    cases = []
    for idx in range(1, EVIDENCE_WAREHOUSE_COUNT + 1):
        warehouse_id, sku_id = keys[(idx * 13) % len(keys)]
        row = inv_by_key[(warehouse_id, sku_id)]
        qty = rng.randint(1, min(row["qty"], 40))
        task = {
            "task_id": f"EW{idx:05d}",
            "warehouse_id": warehouse_id,
            "sku_id": sku_id,
            "qty": qty,
            "direction": "outbound",
            "ship_date": _iso(rng.choice(QUOTE_DATES)),
            "required_before_hour": None,
        }
        cases.append({
            "case_id": f"EW{idx:05d}",
            "domain": "warehouse",
            "task": task,
            "expected_bin": row["bin_id"],
            "expected_qty": row["qty"],
            "required_refs": [
                f"仓库 {warehouse_id}",
                f"库位 {row['bin_id']}",
                f"库存 {sku_id} 可用 {row['qty']}",
            ],
            "ref_prefixes": ["仓库", "库位", "库存"],
        })
    return cases


def build_evidence_supply_cases(lanes, carriers, cards, capacity, rng) -> list[dict]:
    by_lane = {}
    for card in cards:
        by_lane.setdefault(card["lane_id"], []).append(card)
    cap_index = {(row["carrier_id"], row["date"]): row for row in capacity}
    lane_ids = sorted(l for l, group in by_lane.items() if any(c["effective_to"] >= "2026-12-31" for c in group))
    cases = []
    idx = 0
    while len(cases) < EVIDENCE_SUPPLY_COUNT:
        idx += 1
        lane_id = lane_ids[(idx * 17) % len(lane_ids)]
        card = rng.choice(by_lane[lane_id])
        d = rng.choice(QUOTE_DATES)
        cap = cap_index[(card["carrier_id"], _iso(d))]
        remaining = cap["capacity_kg"] - cap["used_kg"]
        weight = round(min(remaining * 0.6, rng.uniform(200, 4000)), 2)
        if weight <= 0:
            continue
        cases.append({
            "case_id": f"ES{len(cases) + 1:05d}",
            "domain": "supply",
            "task": {
                "task_id": f"ES{len(cases) + 1:05d}",
                "lane_id": lane_id,
                "ship_date": _iso(d),
                "weight_kg": weight,
                "required_days": None,
                "carrier_id": card["carrier_id"],
            },
            "expected_carrier": card["carrier_id"],
            "required_refs": [
                f"承运商 {card['carrier_id']}",
                f"线路 {lane_id}",
                f"剩余运力 {remaining} kg",
            ],
            "ref_prefixes": ["承运商", "线路", "剩余运力"],
        })
    return cases


EXCEPTION_KINDS = [
    "NO_LANE",
    "RATE_EXPIRED",
    "TIER_AMBIGUOUS",
    "CLAUSE_MISSING",
    "STOCK_SHORT",
    "BIN_UNAVAILABLE",
    "CAPACITY_SHORT",
    "CUTOFF_MISSED",
]


def build_exception_cases(lanes, cards, no_card_lanes, expired_lanes, warehouses, skus, inventory, capacity, rng) -> list[dict]:
    per_kind = EXCEPTION_CASE_COUNT // 16
    lane_by_id = {lane["lane_id"]: lane for lane in lanes}
    by_lane = {}
    for card in cards:
        by_lane.setdefault(card["lane_id"], []).append(card)
    valid_lane_ids = sorted(set(by_lane) - set(expired_lanes) - set(no_card_lanes))
    inv_by_key = {(row["warehouse_id"], row["sku_id"]): row for row in inventory}
    inv_keys = sorted(k for k, row in inv_by_key.items() if row["qty"] >= 20)
    cap_index = {(row["carrier_id"], row["date"]): row for row in capacity}

    cases: list[dict] = []
    seq = 0

    def add(kind: str, payload: dict, reason: str) -> None:
        nonlocal seq
        seq += 1
        cases.append({
            "case_id": f"EX{seq:05d}",
            "kind": kind,
            "domain": payload.pop("domain"),
            "payload": payload,
            "expect_block_reason": reason,
        })

    for i in range(per_kind):
        lane_id = no_card_lanes[i % len(no_card_lanes)]
        lane = lane_by_id[lane_id]
        d = rng.choice(QUOTE_DATES)
        add("NO_LANE", {
            "domain": "quote",
            "inquiry": {
                "inquiry_id": f"EXQ{seq + 1:05d}", "origin": lane["origin"], "destination": lane["destination"],
                "weight_kg": 320.0, "volume_m3": 1.2, "pieces": 6, "pickup": True, "delivery": True,
                "upstairs": False, "floor": 0, "insured": False, "declared_value": 0.0,
                "quote_date": _iso(d), "preferred": "none",
            },
        }, "NO_LANE")

    for i in range(per_kind):
        lane_id = expired_lanes[i % len(expired_lanes)]
        lane = lane_by_id[lane_id]
        d = rng.choice([date(2026, 11, 10), date(2026, 11, 20), date(2026, 12, 1)])
        add("RATE_EXPIRED", {
            "domain": "quote",
            "inquiry": {
                "inquiry_id": f"EXQ{seq + 1:05d}", "origin": lane["origin"], "destination": lane["destination"],
                "weight_kg": 480.0, "volume_m3": 1.8, "pieces": 8, "pickup": True, "delivery": True,
                "upstairs": False, "floor": 0, "insured": False, "declared_value": 0.0,
                "quote_date": _iso(d), "preferred": "none",
            },
        }, "RATE_EXPIRED")

    for i in range(per_kind):
        lane_id = valid_lane_ids[i % len(valid_lane_ids)]
        lane = lane_by_id[lane_id]
        d = rng.choice(QUOTE_DATES)
        add("TIER_AMBIGUOUS", {
            "domain": "quote",
            "inquiry": {
                "inquiry_id": f"EXQ{seq + 1:05d}", "origin": lane["origin"], "destination": lane["destination"],
                "weight_kg": 96.0, "volume_m3": None, "pieces": 4, "pickup": True, "delivery": True,
                "upstairs": False, "floor": 0, "insured": False, "declared_value": 0.0,
                "quote_date": _iso(d), "preferred": "none",
            },
        }, "TIER_AMBIGUOUS")

    for i in range(per_kind):
        lane_id = valid_lane_ids[i % len(valid_lane_ids)]
        lane = lane_by_id[lane_id]
        d = rng.choice(QUOTE_DATES)
        add("CLAUSE_MISSING", {
            "domain": "quote",
            "inquiry": {
                "inquiry_id": f"EXQ{seq + 1:05d}", "origin": lane["origin"], "destination": lane["destination"],
                "weight_kg": 260.0, "volume_m3": 0.9, "pieces": 5, "pickup": None, "delivery": None,
                "upstairs": False, "floor": 0, "insured": False, "declared_value": 0.0,
                "quote_date": _iso(d), "preferred": "none",
            },
        }, "CLAUSE_MISSING")

    for i in range(per_kind):
        warehouse_id, sku_id = inv_keys[(i * 5) % len(inv_keys)]
        row = inv_by_key[(warehouse_id, sku_id)]
        add("STOCK_SHORT", {
            "domain": "warehouse",
            "task": {
                "task_id": f"EXT{seq + 1:05d}", "warehouse_id": warehouse_id, "sku_id": sku_id,
                "qty": row["qty"] + 200, "direction": "outbound",
                "ship_date": _iso(rng.choice(QUOTE_DATES)), "required_before_hour": None,
            },
        }, "STOCK_SHORT")

    for i in range(per_kind):
        warehouse = warehouses[i % len(warehouses)]
        bulky = max(skus, key=lambda s: s["unit_volume_m3"])
        add("BIN_UNAVAILABLE", {
            "domain": "warehouse",
            "task": {
                "task_id": f"EXT{seq + 1:05d}", "warehouse_id": warehouse["warehouse_id"],
                "sku_id": bulky["sku_id"], "qty": 400, "direction": "inbound",
                "ship_date": _iso(rng.choice(QUOTE_DATES)), "required_before_hour": None,
            },
        }, "BIN_UNAVAILABLE")

    for i in range(per_kind):
        lane_id = valid_lane_ids[i % len(valid_lane_ids)]
        card = by_lane[lane_id][0]
        d = rng.choice(QUOTE_DATES)
        cap = cap_index[(card["carrier_id"], _iso(d))]
        add("CAPACITY_SHORT", {
            "domain": "supply",
            "task": {
                "task_id": f"EXT{seq + 1:05d}", "lane_id": lane_id, "ship_date": _iso(d),
                "weight_kg": cap["capacity_kg"] - cap["used_kg"] + 500.0, "required_days": None,
                "carrier_id": card["carrier_id"],
            },
        }, "CAPACITY_SHORT")

    for i in range(per_kind):
        warehouse = warehouses[i % len(warehouses)]
        add("CUTOFF_MISSED", {
            "domain": "warehouse",
            "task": {
                "task_id": f"EXT{seq + 1:05d}", "warehouse_id": warehouse["warehouse_id"],
                "sku_id": rng.choice([s for w,s in inv_keys if w == warehouse["warehouse_id"]]), "qty": 5, "direction": "outbound",
                "ship_date": _iso(rng.choice(QUOTE_DATES)),
                "required_before_hour": max(0, warehouse["cutoff_hour"] - 4),
            },
        }, "CUTOFF_MISSED")

    return cases


def build_control_cases(lanes, cards, valid_lanes, warehouses, inventory, capacity, rng) -> list[dict]:
    pool = _valid_lane_pool(lanes, cards, valid_lanes)
    lane_by_id = {lane["lane_id"]: lane for lane in lanes}
    pool_ids = sorted(pool)
    inv_keys = sorted({(r["warehouse_id"], r["sku_id"]) for r in inventory if r["qty"] >= 20})
    inv_by_key = {(r["warehouse_id"], r["sku_id"]): r for r in inventory}
    cap_index = {(r["carrier_id"], r["date"]): r for r in capacity}
    controls = []
    for i in range(EXCEPTION_CONTROL_COUNT):
        domain = ["quote", "warehouse", "supply"][i % 3]
        if domain == "quote":
            lane_id = pool_ids[(i * 19) % len(pool_ids)]
            lane = lane_by_id[lane_id]
            d = rng.choice(QUOTE_DATES)
            inquiry, card, expected = _make_quote_payload(rng, lane, pool[lane_id], d, 9000 + i)
            controls.append({"case_id": f"CT{i + 1:04d}", "domain": "quote", "payload": {"inquiry": inquiry},
                             "expected_total_cents": expected})
        elif domain == "warehouse":
            warehouse_id, sku_id = inv_keys[(i * 23) % len(inv_keys)]
            row = inv_by_key[(warehouse_id, sku_id)]
            controls.append({"case_id": f"CT{i + 1:04d}", "domain": "warehouse", "payload": {"task": {
                "task_id": f"CT{i + 1:04d}", "warehouse_id": warehouse_id, "sku_id": sku_id,
                "qty": max(1, min(row["qty"], 10)), "direction": "outbound",
                "ship_date": _iso(rng.choice(QUOTE_DATES)), "required_before_hour": None,
            }}})
        else:
            lane_id = pool_ids[(i * 29) % len(pool_ids)]
            card = rng.choice(pool[lane_id])
            d = rng.choice(QUOTE_DATES)
            cap = cap_index[(card["carrier_id"], _iso(d))]
            remaining = cap["capacity_kg"] - cap["used_kg"]
            controls.append({"case_id": f"CT{i + 1:04d}", "domain": "supply", "payload": {"task": {
                "task_id": f"CT{i + 1:04d}", "lane_id": lane_id, "ship_date": _iso(d),
                "weight_kg": round(max(10.0, remaining * 0.3), 2), "required_days": None,
            }}})
    return controls


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def build_all(seed: int = DATA_SEED) -> dict:
    rng = random.Random(seed)

    cities = build_cities()
    lanes = build_lanes(cities, rng)
    carriers = build_carriers(rng)
    cards, no_card_lanes, expired_lanes = build_rate_cards(lanes, carriers, rng)
    valid_lanes = [lane["lane_id"] for lane in lanes if lane["lane_id"] not in set(no_card_lanes) | set(expired_lanes)]
    warehouses = build_warehouses(rng)
    skus = build_skus(rng)
    inventory = build_inventory(warehouses, skus, rng)
    capacity = build_capacity(carriers, rng)

    quote_cases = build_quote_cases(lanes, cards, valid_lanes, rng)
    evidence_cases = (
        build_evidence_quote_cases(lanes, cards, valid_lanes, rng)
        + build_evidence_warehouse_cases(warehouses, skus, inventory, rng)
        + build_evidence_supply_cases(lanes, carriers, cards, capacity, rng)
    )
    exception_cases = build_exception_cases(
        lanes, cards, no_card_lanes, expired_lanes, warehouses, skus, inventory, capacity, rng
    )
    controls = build_control_cases(lanes, cards, valid_lanes, warehouses, inventory, capacity, rng)

    from .work_orders import make_orders
    entities, extra_cases, extra_controls = make_orders(rng, warehouses, lanes, cards, inventory, skus, capacity)
    exception_cases.extend(extra_cases)
    controls.extend(extra_controls)
    from ..reference import reference_decision
    from collections import defaultdict
    jobs = defaultdict(dict)
    rates = defaultdict(list)
    for card in cards:
        rates[card["lane_id"]].append(card)
    for kind, entries in entities.items():
        for entry in entries:
            jobs[entry["job_id"]][kind] = entry
    indexes = ({(l["origin"],l["destination"]): l["lane_id"] for l in lanes}, rates,
               {w["warehouse_id"]:w for w in warehouses},{s["sku_id"]:s for s in skus},
               {(i["warehouse_id"],i["sku_id"]):i["qty"] for i in inventory},
               {(c["carrier_id"],c["date"]):c["capacity_kg"]-c["used_kg"] for c in capacity}, jobs)
    for case in exception_cases:
        reason = reference_decision(case["payload"], *indexes)
        if reason != case["kind"]:
            raise ValueError(f"合成场景与独立参考判定不符：{case['case_id']} {reason}")
        case["expect_block_reason"] = reason
    for case in controls:
        if reference_decision(case["payload"], *indexes) is not None:
            raise ValueError(f"正常对照构造不满足业务条件：{case['case_id']}")
    for name, rows in entities.items():
        write_json(GENERATED_DIR / (name + ".json"), rows)
    write_json(GENERATED_DIR / "cities.json", cities)
    write_json(GENERATED_DIR / "lanes.json", lanes)
    write_json(GENERATED_DIR / "carriers.json", carriers)
    write_json(GENERATED_DIR / "rate_cards.json", cards)
    write_json(GENERATED_DIR / "warehouses.json", warehouses)
    write_json(GENERATED_DIR / "skus.json", skus)
    write_json(GENERATED_DIR / "inventory.json", inventory)
    write_json(GENERATED_DIR / "capacity.json", capacity)

    write_jsonl(EVAL_DIR / "quote_cases.jsonl", quote_cases)
    write_jsonl(EVAL_DIR / "evidence_cases.jsonl", evidence_cases)
    write_jsonl(EVAL_DIR / "exception_cases.jsonl", exception_cases)
    write_jsonl(EVAL_DIR / "exception_controls.jsonl", controls)

    meta = {
        "seed": seed, "data_version": "2026.12-v2", "source": "虚构示范数据",
        "volumetric_kg_per_m3": VOLUMETRIC,
        "counts": {
            **{name: len(rows) for name,rows in entities.items()},
            "cities": len(cities),
            "lanes": len(lanes),
            "lanes_without_contract": len(no_card_lanes),
            "lanes_expired_only": len(expired_lanes),
            "carriers": len(carriers),
            "rate_cards": len(cards),
            "warehouses": len(warehouses),
            "bins": sum(len(w["bins"]) for w in warehouses),
            "skus": len(skus),
            "inventory_rows": len(inventory),
            "capacity_rows": len(capacity),
            "quote_cases": len(quote_cases),
            "evidence_cases": len(evidence_cases),
            "exception_cases": len(exception_cases),
            "exception_controls": len(controls),
        },
    }
    write_json(GENERATED_DIR / "meta.json", meta)
    return meta


if __name__ == "__main__":
    print(json.dumps(build_all(), ensure_ascii=False, indent=2))
