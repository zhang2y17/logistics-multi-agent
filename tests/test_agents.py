import pytest
from logistics_ma.agents.sales import build_requirement_agent, build_review_agent
from logistics_ma.demo import demo_request
from logistics_ma.graph_kg import KnowledgeGraph
from logistics_ma.service import runtime
from logistics_ma.store import SqliteStore


@pytest.fixture(scope="module")
def app():
    store = SqliteStore(":memory:").load()
    try:
        yield runtime(KnowledgeGraph.from_files(), store)
    finally:
        store.close()


def invoke(app, ident, operation, **extra):
    return app.invoke(
        {"request": {"task": {"job_id": ident, "operation": operation, **extra}}}
    )


@pytest.mark.parametrize(
    "index,op,reason",
    [
        (1, "forecast", "PURCHASE_GAP"),
        (2, "forecast", "INVENTORY_FROZEN"),
        (3, "forecast", "PRODUCTION_CONFLICT"),
        (4, "pick", "PICK_PATH_BLOCKED"),
        (5, "replenish", "REPLENISH_SHORT"),
        (6, "count", "COUNT_VARIANCE"),
        (7, "dispatch", "DEVICE_CONFLICT"),
        (8, "review", "REVIEW_REJECTED"),
    ],
)
def test_role_blocks_with_source(app, index, op, reason):
    result = invoke(app, f"WK{index:04d}", op)
    assert result["block_reason"] == reason and result["decision"] == "block"
    assert all(s["evidence"] for s in result["steps"])


def test_forecast_changes_all_dependent_quantities(app):
    old = invoke(app, "WK0009", "forecast", demand_qty=7)["plan"]
    new = invoke(app, "WK0009", "forecast", demand_qty=15)
    assert [s["role"] for s in new["steps"]] == [
        "inventory",
        "purchase",
        "production_plan",
        "logistics",
    ]
    assert old["purchase_qty"] == old["produce_qty"] == 0
    assert new["plan"]["purchase_qty"] == new["plan"]["produce_qty"] == 8
    assert new["plan"]["ship_qty"] == 15 and new["plan"]["unmet_qty"] == 0


@pytest.mark.parametrize(
    "op", ["inbound", "pick", "count", "replenish", "dispatch", "review"]
)
def test_healthy_operations_have_evidence(app, op):
    result = invoke(app, "WK0009", op)
    assert result["decision"] == "issue" and result["evidence"]


def test_two_simultaneous_jobs_cannot_share_devices(app):
    task = {"job_id": "WK0009", "operation": "dispatch"}
    result = app.invoke({"request": {"batch": [task, task]}})
    assert [r["decision"] for r in result["steps"]] == ["issue", "block"]
    assert len({r["resource_id"] for r in result["plan"]["allocations"]}) == 3


def test_text_to_review_chain(app):
    request = demo_request("ready")
    request.pop("inquiry")
    request["text"] = (
        "宝鸡到临汾，10件，494.3公斤，1.516立方米，不提货，需送货，2026-12-05"
    )
    result = app.invoke({"request": request})
    assert result["decision"] == "issue" and result["review_result"]["reason"] == "NONE"
    assert {"requirement", "resource_query", "pricing", "review"} <= {
        r.agent for r in result["trace"]
    }


@pytest.mark.parametrize(
    "delta",
    [{"insured": True}, {"upstairs": True}, {"weight_kg": 1}, {"volume_m3": 0.1}],
)
def test_incomplete_fee_or_mismatched_goods_blocks(app, delta):
    request = demo_request("ready")
    request["inquiry"].update(delta)
    assert app.invoke({"request": request})["decision"] == "block"


def test_unsigned_carrier_is_not_assigned(app):
    state = app.invoke(
        {
            "request": {
                "task": dict(
                    task_id="demo",
                    lane_id="L0001",
                    carrier_id="C001",
                    ship_date="2026-12-05",
                    weight_kg=1,
                )
            }
        }
    )
    assert state["block_reason"] == "NO_LANE"


def test_review_cannot_issue_on_changed_draft(app):
    output = app.invoke({"request": demo_request("ready")})
    q = output["quote"]
    graph = build_review_agent()
    for delta in ({"total_cents": 1}, {"contract_id": "CT000000"}):
        r = graph.invoke(
            {
                "review_input": {
                    "quote": q,
                    "draft": dict(q, **delta),
                    "evidence": q["evidence"],
                }
            }
        )
        assert r["result"]["reason"] == "REVIEW_REJECTED"


def test_unconfirmed_optional_service_needs_clarification(app):
    req = demo_request("ready")
    req.pop("inquiry")
    req["text"] = (
        "宝鸡到临汾，10件，494.3公斤，1.516立方米，不提货，需要送货，2026-12-05，保价待定"
    )
    out = app.invoke({"request": req})
    assert out["decision"] == "block" and "insured" in out["intake_result"]["missing"]


def test_unconfirmed_model_cannot_waive_requested_service(app, monkeypatch):
    from logistics_ma import config
    from logistics_ma.agents import sales

    monkeypatch.setattr(config, "AI_BASE_URL", "test-only")
    monkeypatch.setattr(config, "AI_MODEL", "test")
    monkeypatch.setattr(
        sales,
        "model_extract",
        lambda fields: {k: v for k, v in fields.items() if k != "insured"},
    )
    from logistics_ma.agents import proposal

    monkeypatch.setattr(
        proposal,
        "model_outline",
        lambda o: proposal.Outline(sections=["decision", "next_step", "evidence"]),
    )
    req = demo_request("ready")
    req.pop("inquiry")
    req["text"] = (
        "宝鸡到临汾，10件，494.3公斤，1.516立方米，不提货，需送货，2026-12-05，需要保价"
    )
    state = app.invoke({"request": req})
    assert state["decision"] == "block" and state["quote"]["total_cents"] is None
