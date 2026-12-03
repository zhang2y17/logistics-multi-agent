import json

import pytest

from logistics_ma import config
from logistics_ma.agents.quote import build_quote_agent
from logistics_ma.agents.supply import build_supply_agent
from logistics_ma.agents.supervisor import build_supervisor
from logistics_ma.agents.warehouse import build_warehouse_agent
from logistics_ma.demo import demo_request
from logistics_ma.graph_kg import KnowledgeGraph
from logistics_ma.store import SqliteStore


@pytest.fixture(scope="module")
def supervisor():
    graph = KnowledgeGraph.from_files()
    store = SqliteStore(":memory:").load()
    try:
        yield build_supervisor(graph, store, {
            "quote": build_quote_agent(graph), "supply": build_supply_agent(graph, store),
            "warehouse": build_warehouse_agent(graph, store),
        })
    finally:
        store.close()


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setattr(config, "AI_BASE_URL", "")


@pytest.mark.parametrize(("scenario", "reason"), [
    ("stock", "STOCK_SHORT"), ("capacity", "CAPACITY_SHORT"), ("cutoff", "CUTOFF_MISSED"),
])
def test_can_price_but_cannot_dispatch(supervisor, scenario, reason):
    request = demo_request(scenario)
    only_price = supervisor.invoke({"request": {"inquiry": request["inquiry"]}})
    assert only_price["quote"]["decision"] == "issue"
    output = supervisor.invoke({"request": request})
    assert output["decision"] == "block" and output["block_reason"] == reason
    assert output["quote"]["decision"] == "block"
    assert all(output["quote"][key] is None for key in ("breakdown", "total_cents", "transit_days"))
    assert all(not ref.startswith("时效 ") for ref in output["evidence"])
    assert output["proposal"]["status"] == "待确认" and "元" not in output["proposal"]["text"]
    assert str(only_price["quote"]["total_cents"]) not in str(output["trace"])


def test_dispatch_uses_priced_carrier(supervisor):
    output = supervisor.invoke({"request": demo_request("ready")})
    assert output["decision"] == "issue"
    assert output["supply"]["carrier_id"] == output["quote"]["carrier_id"]
    assert {step.agent for step in output["trace"]} >= {"quote", "warehouse", "supply"}
    assert output["proposal"]["status"] == "已核价" and output["proposal"]["mode"] == "rules"
    assert f"{output['quote']['total_cents'] / 100:.2f} 元" in output["proposal"]["text"]


@pytest.mark.parametrize("override", [
    {"lane_id": "L0000"}, {"carrier_id": "C000"}, {"weight_kg": 1}, {"required_days": 1},
    {"direction": "inbound"}, {"warehouse_id": "WH-XA"}, {"ship_date": "2099-01-01"},
    {"required_days": "无"}, {"sku_id": "SKU9999"},
])
def test_mismatched_or_incomplete_task(supervisor, override):
    request = demo_request("ready")
    request["task"].update(override)
    output = supervisor.invoke({"request": request})
    assert output["decision"] == "block" and output["proposal"]["status"] == "待确认"
    assert output["quote"]["total_cents"] is None


@pytest.mark.parametrize("task", [None, {}, "缺失"])
def test_malformed_task_never_falls_back_to_price_only(supervisor, task):
    request = demo_request("ready")
    request["task"] = task
    assert supervisor.invoke({"request": request})["decision"] == "block"


def test_blocked_quote_skips_unsatisfiable_dispatch(supervisor):
    request = demo_request("ready")
    request["inquiry"].pop("weight_kg")
    output = supervisor.invoke({"request": request})
    assert output["decision"] == "block" and output["block_reason"] == "CLAUSE_MISSING"
    assert "supply" not in output and "warehouse" not in output


@pytest.mark.parametrize("inquiry", [None, "缺失", {"inquiry_id": 42}])
def test_malformed_inquiry_cannot_fall_through_to_warehouse(supervisor, inquiry):
    request = demo_request("ready")
    request["inquiry"] = inquiry
    output = supervisor.invoke({"request": request})
    assert output["decision"] == "block" and output["intent"] == "mixed"
    assert output["proposal"]["status"] == "待确认"


@pytest.mark.parametrize("case_id", ["EX00221", "EX00226"])
def test_frozen_cutoff_cases_have_two_blocking_facts(case_id):
    # Re-evaluate the ORIGINAL documents against their ORIGINAL warehouse snapshot.
    base=config.PROJECT_ROOT / "archive/2026-12-03-v1/data"
    cases=[json.loads(line) for line in (base/"eval/exception_cases.jsonl").read_text(encoding="utf-8").splitlines()]
    case=next(c for c in cases if c["case_id"]==case_id)
    graph=KnowledgeGraph.from_files(base/"generated")
    store=SqliteStore(":memory:").load(base/"generated")
    try:
        output=build_warehouse_agent(graph,store).invoke(case["payload"])["result"]
        assert output["block_reason"]==case["expect_block_reason"]=="CUTOFF_MISSED"
        assert any("可用库存" in w for w in output["warnings"])
        assert any("截单" in w for w in output["warnings"])
    finally:
        store.close()


@pytest.mark.parametrize(("count", "decision"), [(10, "issue"), (9, "block"), (0, "block")])
def test_stocktake_compares_physical_and_recorded_quantity(supervisor, count, decision):
    task = dict(demo_request("ready")["task"], direction="stocktake", ship_date="2026-12-05", qty=count)
    result = supervisor.invoke({"request": {"task": task}})
    assert result["decision"] == decision
    assert result["warehouse"]["allocated_qty"] == 0
    assert f"盘点 实盘 {count}" in result["evidence"]
