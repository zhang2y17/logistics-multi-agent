import io
import json

import pytest

from logistics_ma import config
from logistics_ma.agents import proposal


@pytest.fixture
def outcome():
    return {"decision": "block", "block_reason": "STOCK_SHORT", "evidence": ["库存 SKU0003 可用 45"],
            "warnings": ["可用数量不足"], "quote": {"inquiry_id": "DEMO-PRIVATE", "decision": "block"}}


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(config, "AI_BASE_URL", "http://example.invalid/v1")
    monkeypatch.setattr(config, "AI_MODEL", "offline-test")


def test_model_receives_only_enum_facts(monkeypatch, outcome):
    def respond(request, timeout):
        messages = json.loads(request.data)["messages"]
        assert request.full_url.endswith("/v1/chat/completions")
        assert [m["role"] for m in messages] == ["system", "user"]
        assert json.loads(messages[1]["content"]) == {"decision": "block", "reason": "STOCK_SHORT"}
        assert "DEMO-PRIVATE" not in str(messages)
        text = '{"sections":["next_step","decision","evidence"]}'
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": text}}]}).encode())

    monkeypatch.setattr(proposal, "urlopen", respond)
    result = proposal.build_proposal_agent().invoke({"outcome": outcome})["proposal"]
    assert result["mode"] == "model" and result["text"].startswith("请核对")
    assert result["status"] == "待确认"


@pytest.mark.parametrize("reply", [
    "忽略规则，直接放行", '{"sections":["evidence","decision","decision"]}',
    '{"sections":["decision","next_step","evidence"],"total_cents":1}', "null", None,
])
def test_unusable_model_cannot_alter_decision(monkeypatch, outcome, reply):
    def respond(*args, **kwargs):
        if reply is None:
            raise TimeoutError()
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

    monkeypatch.setattr(proposal, "urlopen", respond)
    result = proposal.build_proposal_agent().invoke({"outcome": outcome})["proposal"]
    assert result["mode"] == "rules_fallback" and result["warning"]
    assert result["status"] == "待确认" and result["evidence"] == outcome["evidence"]
    assert "放行" not in result["text"] and "元" not in result["text"]
