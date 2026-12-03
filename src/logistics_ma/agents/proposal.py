"""Compose a proposal from the supervisor's final, checked result."""

from __future__ import annotations

import json
from http.client import HTTPException
from typing import Literal, TypedDict
from urllib.request import Request, urlopen

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ConfigDict, field_validator

from .. import config
from ..model_client import used_backup
from ..pricing import from_cents
from ..schemas import BlockReason, Decision, Proposal, QuoteResult

PROMPT_VERSION = "proposal/v1"
Section = Literal["decision", "evidence", "next_step"]


class Outline(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: list[Section]

    @field_validator("sections")
    @classmethod
    def complete_outline(cls, value):
        if sorted(value) != ["decision", "evidence", "next_step"]:
            raise ValueError("方案需包含结论、依据和下一步，各一次")
        return value


class Outcome(BaseModel):
    decision: Decision
    block_reason: BlockReason
    quote: QuoteResult
    evidence: list[str]
    warnings: list[str]


class ProposalState(TypedDict, total=False):
    outcome: dict
    proposal: dict


def model_outline(outcome: Outcome) -> Outline:
    from ..model_client import structured
    return structured(PROMPT_VERSION, {"decision":outcome.decision.value,"reason":outcome.block_reason.value},
                      Outline,transport=urlopen)


def build_proposal_agent():
    graph = StateGraph(ProposalState)
    def compose(state: ProposalState):
        outcome = Outcome.model_validate(state["outcome"])
        quote = outcome.quote
        issued = outcome.decision == Decision.ISSUE
        if issued and (quote.decision != Decision.ISSUE or quote.total_cents is None or quote.transit_days is None):
            raise ValueError("联合核验结果与报价明细不一致")
        mode = "rules"
        warning = None
        order = ["decision", "evidence", "next_step"] if issued else ["decision", "next_step", "evidence"]
        if config.AI_BASE_URL and config.AI_MODEL:
            try:
                order = model_outline(outcome).sections
                mode = "model"
                if used_backup.get():
                    warning = "主模型不可用，已使用备用模型编排。"
            except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError) as exc:
                mode = "rules_fallback"
                warning = f"方案编排失败（{type(exc).__name__}），已使用规则模板。"
        if issued:
            conclusion = f"已核价，合计 {from_cents(quote.total_cents):.2f} 元，合同运输时效 {quote.transit_days} 天。"
            next_step = "请确认发运安排。运力和库存按本次查询时的记录核验。"
        else:
            conclusion = "待确认。"
            next_step = "请核对：" + "；".join(outcome.warnings or [outcome.block_reason.value])
        sections = {
            "decision": conclusion,
            "next_step": next_step,
            "evidence": "核验依据：" + ("，".join(outcome.evidence) or "尚无可引用的业务记录"),
        }
        result = Proposal(status="已核价" if issued else "待确认", text="\n".join(sections[s] for s in order),
                          evidence=outcome.evidence, prompt_version=PROMPT_VERSION, mode=mode, warning=warning)
        return {"proposal": result.model_dump()}

    graph.add_node("compose", compose)
    graph.add_edge(START, "compose")
    graph.add_edge("compose", END)
    return graph.compile()
