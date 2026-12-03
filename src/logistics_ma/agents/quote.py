"""Sales quoting agent (frame 6).

The agent parses the inquiry, retrieves versioned contract rates through
SPARQL, prices with the deterministic kernel, and emits a result whose every
number carries a contract reference. It never asks a language model for a
price.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..resource_chain import route_chain
from ..pricing import compute_quote, to_cents
from ..schemas import BlockReason, ChargeBreakdown, Decision, Inquiry, QuoteResult, RateCard


class QuoteState(TypedDict, total=False):
    inquiry: dict
    inquiry_obj: Inquiry
    cards: list
    chosen: dict
    breakdown: dict
    result: dict
    block: str
    warnings: list
    evidence: list


def build_resource_query_agent(graph_kg):
    graph = StateGraph(QuoteState)
    route = route_chain(graph_kg)
    def lookup(state: QuoteState):
        inquiry = Inquiry.model_validate(state["inquiry_obj"])
        lane = route.invoke({"origin":inquiry.origin,"destination":inquiry.destination})
        if not lane:
            return {"block":BlockReason.NO_LANE.value,"warnings":["线路目录无匹配记录"]}
        cards = [c for c in graph_kg.contracts_for(inquiry.origin, inquiry.destination, inquiry.quote_date)
                 if c["lane_id"] == lane]
        if cards:
            return {"cards": cards}
        if graph_kg.has_contract(inquiry.origin, inquiry.destination):
            return {"block": BlockReason.RATE_EXPIRED.value,
                    "warnings": [f"{inquiry.quote_date} 无有效合同版本，历史版本已过期"]}
        return {"block": BlockReason.NO_LANE.value,
                "warnings": [f"未找到 {inquiry.origin} 至 {inquiry.destination} 的合同线路"]}
    graph.add_node("lookup",lookup)
    graph.add_edge(START,"lookup")
    graph.add_edge("lookup",END)
    return graph.compile()


def build_pricing_agent():
    graph = StateGraph(QuoteState)
    def select(state: QuoteState):
        inquiry = Inquiry.model_validate(state["inquiry_obj"])
        scored = []
        for raw in state["cards"]:
            card = RateCard.model_validate(raw)
            breakdown = compute_quote(card, inquiry)
            scored.append((card, breakdown, to_cents(breakdown.total)))
        if inquiry.preferred == "transit":
            scored.sort(key=lambda item: (item[0].transit_days, item[2], item[0].contract_id))
        else:
            scored.sort(key=lambda item: (item[2], item[0].contract_id))
        card, breakdown, _ = scored[0]
        return {"chosen": card.model_dump(), "breakdown": breakdown.model_dump()}
    graph.add_node("select",select)
    graph.add_edge(START,"select")
    graph.add_edge("select",END)
    return graph.compile()


def build_quote_agent(graph_kg):
    def parse(state: QuoteState):
        try:
            inquiry = Inquiry.model_validate(state["inquiry"])
        except ValueError:
            return {"block": BlockReason.CLAUSE_MISSING.value,
                    "warnings": ["请核对询价起讫地、重量、体积、日期及服务条款。"]}
        if inquiry.volume_m3 is None:
            return {"block": BlockReason.TIER_AMBIGUOUS.value,
                    "warnings": ["体积未确认，计费重量可能跨档，暂不出整票金额"]}
        if inquiry.pickup is None or inquiry.delivery is None:
            return {"block": BlockReason.CLAUSE_MISSING.value,
                    "warnings": ["提货与送货条款未确认，暂不出整票金额"]}
        if (inquiry.insured and inquiry.declared_value <= 0) or (inquiry.upstairs and inquiry.floor <= 0):
            return {"block": BlockReason.CLAUSE_MISSING.value, "warnings":["请确认保价货值或上楼层数"]}
        return {"inquiry_obj": inquiry, "warnings": []}

    def compose(state: QuoteState):
        card = RateCard.model_validate(state["chosen"])
        inquiry = Inquiry.model_validate(state["inquiry_obj"])
        breakdown = ChargeBreakdown.model_validate(state["breakdown"])
        evidence = [
            f"合同 {card.contract_id} v{card.version}",
            f"线路 {card.lane_id}",
            f"时效 {card.transit_days} 天",
        ]
        result = QuoteResult(
            inquiry_id=inquiry.inquiry_id,
            decision=Decision.ISSUE,
            carrier_id=card.carrier_id,
            contract_id=card.contract_id,
            contract_version=card.version,
            lane_id=card.lane_id,
            breakdown=breakdown,
            total_cents=to_cents(breakdown.total),
            transit_days=card.transit_days,
            warnings=list(state.get("warnings", [])),
            evidence=evidence,
        )
        return {"result": result.model_dump(), "evidence": evidence}

    def verify(state: QuoteState):
        result = QuoteResult.model_validate(state["result"])
        parts = (
            to_cents(result.breakdown.linehaul)
            + to_cents(result.breakdown.pickup_fee)
            + to_cents(result.breakdown.delivery_fee)
            + to_cents(result.breakdown.upstairs_fee)
            + to_cents(result.breakdown.insurance_fee)
        )
        if parts != result.total_cents:
            raise ValueError("金额自检失败：分项合计与总额不一致")
        if len(result.evidence) < 3:
            raise ValueError("证据链不完整：合同、线路、时效三项必须齐全")
        return {}

    def blocked(state: QuoteState):
        result = QuoteResult(
            inquiry_id=str(state.get("inquiry", {}).get("inquiry_id", "unknown")),
            decision=Decision.BLOCK,
            block_reason=BlockReason(state["block"]),
            warnings=list(state.get("warnings", [])),
            evidence=[],
        )
        return {"result": result.model_dump(), "evidence": []}

    workflow = StateGraph(QuoteState)
    workflow.add_node("parse", parse)
    workflow.add_node("lookup", build_resource_query_agent(graph_kg))
    workflow.add_node("select", build_pricing_agent())
    workflow.add_node("compose", compose)
    workflow.add_node("verify", verify)
    workflow.add_node("blocked", blocked)

    workflow.add_edge(START, "parse")
    workflow.add_conditional_edges("parse", lambda s: "block" if s.get("block") else "lookup",
                                   {"block": "blocked", "lookup": "lookup"})
    workflow.add_conditional_edges("lookup", lambda s: "block" if s.get("block") else "select",
                                   {"block": "blocked", "select": "select"})
    workflow.add_edge("select", "compose")
    workflow.add_edge("compose", "verify")
    workflow.add_edge("verify", END)
    workflow.add_edge("blocked", END)
    return workflow.compile()


def quote_summary(result: dict) -> str:
    if result["decision"] == Decision.BLOCK.value:
        return f"暂不出价：{result['block_reason']}"
    return f"{result['contract_id']} v{result['contract_version']}，{result['total_cents'] / 100:.2f} 元"
