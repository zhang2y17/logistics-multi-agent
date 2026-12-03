"""Requirements intake and final independent checks for a sales proposal."""

import re
from typing import TypedDict, Literal
from http.client import HTTPException
from pydantic import ConfigDict
from .. import config
from ..engineering import redact_pii
from ..model_client import used_backup
from ..model_client import structured
from langgraph.graph import StateGraph, START, END
from pydantic import BaseModel, Field, ValidationError

from ..schemas import Inquiry, QuoteResult
from ..pricing import to_cents, from_cents


class Intake(BaseModel):
    inquiry: dict | None = None
    text: str = Field(default="", max_length=4000)
    inquiry_id: str = "INQUIRY"


class IntakeState(TypedDict, total=False):
    intake: dict
    parsed: dict
    missing: list[str]
    evidence: list[str]
    model_mode: str


def extract_fields(text, cities):
    text = re.sub(r"不需要|不需|无需|不用", "不", text)
    text = re.sub(r"(?:需要|要)(?=提货|送货|保价|上楼)", "需", text)
    fields = {}
    route = re.search(
        r"([\u4e00-\u9fff]{2,8}?)(?:到|至|发往)([\u4e00-\u9fff]{2,8})", text
    )
    if route:
        origins = [c for c in cities if route.group(1).endswith(c)]
        dests = [c for c in cities if route.group(2).startswith(c)]
        if origins and dests:
            fields.update(origin=origins[0], destination=dests[0])
    for key, regex in {
        "weight_kg": r"(\d+(?:\.\d+)?)\s*(?:公斤|千克|kg)",
        "volume_m3": r"(\d+(?:\.\d+)?)\s*(?:立方米|m³|m3)",
        "quote_date": r"(\d{4}-\d{2}-\d{2})",
        "pieces": r"(\d+)\s*件",
        "floor": r"(\d+)\s*楼",
        "declared_value": r"货值\s*(\d+(?:\.\d+)?)\s*元",
    }.items():
        hits = re.findall(regex, text, re.I)
        if len(set(hits)) == 1:
            fields[key] = hits[0] if key == "quote_date" else float(hits[0])
    for key, positive, negative in [
        ("pickup", "需提货", "不提货"),
        ("delivery", "需送货", "不送货"),
        ("insured", "需保价", "不保价"),
        ("upstairs", "需上楼", "不上楼"),
    ]:
        if (positive in text) != (negative in text):
            fields[key] = positive in text
    return fields


class FieldSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: list[str]


class ReviewFindings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    findings: list[Literal["amount", "contract", "carrier", "warehouse"]]


def model_extract(values):
    chosen = structured("requirement/v1", values, FieldSelection).fields
    if set(chosen) - values.keys():
        raise ValueError("抽取响应包含未知字段")
    return {k: values[k] for k in chosen}


def model_review(checks):
    return structured("review/v1", checks, ReviewFindings).findings


def build_requirement_agent(cities):
    graph = StateGraph(IntakeState)

    def intake(state):
        raw = Intake.model_validate(state["intake"])
        mode = "structured"
        ambiguous = []
        if raw.inquiry is None:
            values = extract_fields(
                redact_pii(raw.text), cities
            )  # untrusted input: only supported business fields leave this node
            mode = "rules"
            for label, field in (("保价", "insured"), ("上楼", "upstairs")):
                if label in raw.text and field not in values:
                    ambiguous.append(field)
            if config.AI_BASE_URL and config.AI_MODEL:
                try:
                    selected = model_extract(values)
                    ambiguous.extend(sorted(values.keys() - selected.keys()))
                    values = selected
                    mode = "backup_model" if used_backup.get() else "model"
                except (
                    ValueError,
                    OSError,
                    HTTPException,
                    KeyError,
                    IndexError,
                    TypeError,
                ) as exc:
                    mode = "rules_fallback:" + type(exc).__name__
            values["inquiry_id"] = raw.inquiry_id
        else:
            values = raw.inquiry
        required = (
            "origin",
            "destination",
            "weight_kg",
            "volume_m3",
            "quote_date",
            "pickup",
            "delivery",
        )
        missing = ambiguous + [k for k in required if values.get(k) is None]
        if values.get("insured") and not values.get("declared_value"):
            missing.append("declared_value")
        if values.get("upstairs") and not values.get("floor"):
            missing.append("floor")
        try:
            parsed = Inquiry.model_validate(values).model_dump()
        except ValidationError as exc:
            missing.extend(str(e["loc"][0]) for e in exc.errors())
            parsed = dict(values)
        return {
            "parsed": parsed,
            "missing": list(dict.fromkeys(missing)),
            "model_mode": mode,
            "evidence": [
                f"询价 {raw.inquiry_id}",
                "明确字段 " + ",".join(sorted(values)),
            ],
        }

    graph.add_node("extract", intake)
    graph.add_edge(START, "extract")
    graph.add_edge("extract", END)
    return graph.compile()


class ReviewInput(BaseModel):
    quote: QuoteResult
    draft: dict
    evidence: list[str] = Field(min_length=1)
    carrier_id: str | None = None
    warehouse_ok: bool | None = None
    proposal_text: str | None = None


class ReviewState(TypedDict, total=False):
    review_input: dict
    result: dict


class ReviewResult(BaseModel):
    role: str = "review"
    reason: str
    findings: list[str]
    evidence: list[str]
    model_mode: str = "rules"


def build_review_agent():
    graph = StateGraph(ReviewState)

    def review(state):
        value = ReviewInput.model_validate(state["review_input"])
        q = value.quote
        findings = []
        if q.decision != "issue" or not q.contract_id or not q.breakdown:
            findings.append("合同明细缺失")
        else:
            parts = sum(
                to_cents(getattr(q.breakdown, k))
                for k in (
                    "linehaul",
                    "pickup_fee",
                    "delivery_fee",
                    "upstairs_fee",
                    "insurance_fee",
                )
            )
            if value.draft.get("total_cents") != parts or q.total_cents != parts:
                findings.append("方案金额与合同分项不一致")
            if value.proposal_text is not None:
                amount = re.findall(r"合计 ([0-9]+\.[0-9]{2}) 元", value.proposal_text)
                if (
                    amount != [str(from_cents(parts))]
                    or f"合同运输时效 {q.transit_days} 天" not in value.proposal_text
                ):
                    findings.append("正文金额或时效与计算结果不一致")
            if value.draft.get("contract_id") != q.contract_id:
                findings.append("引用合同不一致")
            if value.carrier_id is not None and value.carrier_id != q.carrier_id:
                findings.append("合同与运力承运商不一致")
            if value.warehouse_ok is False:
                findings.append("仓储未确认")
        mode = "rules"
        if config.AI_BASE_URL and config.AI_MODEL:
            checks = dict(
                amount="方案金额与合同分项不一致" in findings,
                contract="引用合同不一致" in findings or "合同明细缺失" in findings,
                carrier="合同与运力承运商不一致" in findings,
                warehouse="仓储未确认" in findings,
            )
            try:
                notes = model_review(checks)
                findings.extend("模型建议复核 " + n for n in notes)
                mode = "backup_model" if used_backup.get() else "model"
            except (
                ValueError,
                OSError,
                HTTPException,
                KeyError,
                IndexError,
                TypeError,
            ) as exc:
                mode = "rules_fallback:" + type(exc).__name__
        result = ReviewResult(
            model_mode=mode,
            reason="REVIEW_REJECTED" if findings else "NONE",
            findings=findings,
            evidence=value.evidence,
        )
        return {"result": result.model_dump()}

    graph.add_node("inspect", review)
    graph.add_edge(START, "inspect")
    graph.add_edge("inspect", END)
    return graph.compile()
