"""Supervisor agent.

Routes a request to the right domain agent and, for mixed requests, enforces
the cross-agent contract: a quote may not be issued until supply has confirmed
capacity and the warehouse has confirmed it can ship. The supervisor never
computes a price or a stock level itself.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from ..schemas import AgentTrace, BlockReason, Decision, QuoteResult, SupervisorOutput, SupplyTask
from decimal import Decimal
from ..graph_kg import PREFIX
from .planning import WorkCoordinator
from .sales import build_requirement_agent, build_review_agent
from .proposal import build_proposal_agent


class SupervisorState(TypedDict, total=False):
    request: dict
    intent: str
    quote: dict
    supply: dict
    warehouse: dict
    decision: str
    block_reason: str
    trace: list
    evidence: list
    warnings: list
    supply_task: dict
    conflict: str
    proposal: dict
    plan: dict
    steps: list
    intake_result: dict
    review_result: dict


def build_supervisor(graph_kg, store, agents: dict, checkpointer=None):
    quote_agent = agents["quote"]
    warehouse_agent = agents["warehouse"]
    supply_agent = agents["supply"]
    proposal_agent = build_proposal_agent()

    review_agent = build_review_agent()
    work = WorkCoordinator(graph_kg, store, supply_agent, quote_agent, review_agent)
    cities = {r["city"].value for r in graph_kg.store.query(PREFIX+"SELECT DISTINCT ?city WHERE { ?s lg:origin ?city }")}
    intake_agent = build_requirement_agent(cities)

    def run_work(state):
        request=state["request"]
        tasks=request.get("batch")
        if tasks is None:
            return work.invoke(request["task"])
        reservations=[]
        results=[]
        evidence=[]
        for task in tasks:
            result=work.invoke(task,reservations)
            results.append(result)
            evidence.extend(result["evidence"])
            if result["decision"]=="issue":
                for row in result["steps"]:
                    reservations.extend(row.get("allocation",[]))
        first=next((r["block_reason"] for r in results if r["decision"]=="block"),"NONE")
        return dict(decision="issue" if first=="NONE" else "block",block_reason=first,steps=results,
                    plan={"allocations":reservations},evidence=evidence)

    def read_inquiry(state):
        request=dict(state["request"])
        inp=intake_agent.invoke({"intake":{"text":request.get("text",""),"inquiry":request.get("inquiry")
                    if isinstance(request.get("inquiry"),dict) else None,"inquiry_id":request.get("request_id","unknown")}})
        request["inquiry"]=inp["parsed"]
        return {"request":request,"intake_result":{k:inp[k] for k in ("parsed","missing","evidence","model_mode")}}

    def route(state: SupervisorState):
        request = state["request"]
        has_inquiry = isinstance(request.get("inquiry"), dict)
        task = request.get("task") if isinstance(request.get("task"), dict) else None
        if "batch" in request or (task and "job_id" in task and "inquiry" not in request and "text" not in request):
            return {"intent":"work"}
        if "text" in request:
            return {"intent":"mixed"}
        if "inquiry" in request and "task" in request:
            return {"intent": "mixed"}
        if has_inquiry:
            return {"intent": "quote"}
        if task and "warehouse_id" in task:
            return {"intent": "warehouse"}
        if task and "lane_id" in task:
            return {"intent": "supply"}
        raise ValueError("请求既没有询价也没有任务，无法路由")

    def run_quote(state: SupervisorState):
        inquiry = state["request"]["inquiry"]
        candidate=quote_agent.invoke({"inquiry": inquiry if isinstance(inquiry, dict) else {}})
        result=candidate["result"]
        intake=state.get("intake_result")
        if intake and intake["missing"] and result["decision"]=="issue":
            result=QuoteResult(inquiry_id=result["inquiry_id"],decision="block",block_reason="CLAUSE_MISSING",
                    warnings=["需确认字段 "+", ".join(intake["missing"])]).model_dump()
        trace = [AgentTrace(agent="quote", step="pricing",
                            summary=f"合同核价 {result['decision']}",
                            ok=result["decision"] == Decision.ISSUE.value)]
        if intake:
            roles=[AgentTrace(agent="requirement",step="extract",summary=intake["model_mode"],ok=not intake["missing"])]
            if candidate.get("cards"):
                roles.append(AgentTrace(agent="resource_query",step="contract_search",summary="有效候选合同 "+str(len(candidate["cards"]))))
            if candidate.get("chosen"):
                roles.append(AgentTrace(agent="pricing",step="compute",summary="分项核价完成"))
            trace=roles+trace
        return {"quote": result, "trace": trace,
                "evidence": list(result.get("evidence", [])),
                "warnings": list(result.get("warnings", []))}

    def bind_dispatch(state: SupervisorState):
        request = state["request"]
        inquiry = request["inquiry"]
        task = request.get("task")
        quote = state["quote"]
        if not isinstance(task, dict) or task.get("direction") != "outbound":
            return {"conflict": "联合报价需要同一票货的出库任务。"}
        supply = {
            "lane_id": quote["lane_id"], "carrier_id": quote["carrier_id"],
            "weight_kg": inquiry["weight_kg"], "ship_date": inquiry["quote_date"], **task,
        }
        try:
            bound = SupplyTask.model_validate(supply)
        except ValidationError:
            return {"conflict": "运力任务字段缺失或格式无效。"}
        if bound.lane_id != quote["lane_id"] or bound.carrier_id != quote["carrier_id"]:
            return {"conflict": "任务线路或承运商与计价合同不一致。"}
        if bound.weight_kg != float(inquiry["weight_kg"]):
            return {"conflict": "询价重量与申请运力的重量不一致。"}
        if bound.required_days is not None and quote["transit_days"] > bound.required_days:
            return {"conflict": "所选合同的运输时效无法满足要求。"}
        if bound.ship_date != inquiry["quote_date"]:
            cards = graph_kg.contracts_for(inquiry["origin"], inquiry["destination"], bound.ship_date)
            if not any((c["contract_id"], c["version"]) == (quote["contract_id"], quote["contract_version"])
                       for c in cards):
                return {"conflict": "计价合同版本在发运日无效。"}
        if graph_kg.warehouse_city(task.get("warehouse_id", "")) != inquiry["origin"]:
            return {"conflict": "出库仓与线路起点不匹配，需确认接驳安排。"}
        try:
            sku = graph_kg.sku(task["sku_id"])
            qty = int(task["qty"])
            if qty != inquiry.get("pieces"):
                return {"conflict":"本次单品询价的件数与出库数量不一致。"}
            for field, unit in (("weight_kg","unit_weight_kg"),("volume_m3","unit_volume_m3")):
                if Decimal(str(inquiry[field])) != Decimal(str(sku[unit]))*qty:
                    return {"conflict":"询价重量或体积与出库货品数量不一致，请复核。"}
        except (ValueError, KeyError, TypeError):
            return {"conflict":"出库明细无法验证。"}
        return {"supply_task": bound.model_dump()}

    def run_supply(state: SupervisorState):
        task = state.get("supply_task", state["request"]["task"])
        result = supply_agent.invoke({"task": task})["result"]
        trace = list(state.get("trace", [])) + [AgentTrace(
            agent="supply", step="capacity",
            summary=f"{result['decision']} {result.get('carrier_id') or ''}".strip(),
            ok=result["decision"] == Decision.ISSUE.value)]
        return {"supply": result, "trace": trace,
                "evidence": _merge(state.get("evidence", []), result.get("evidence", [])),
                "warnings": _merge(state.get("warnings", []), result.get("warnings", []))}

    def run_warehouse(state: SupervisorState):
        request = state["request"]
        task = dict(request["task"])
        if "ship_date" not in task and request.get("inquiry"):
            task["ship_date"] = request["inquiry"]["quote_date"]
        result = warehouse_agent.invoke({"task": task})["result"]
        trace = list(state.get("trace", [])) + [AgentTrace(
            agent="warehouse", step="stock",
            summary=f"{result['decision']} {result.get('bin_id') or ''}".strip(),
            ok=result["decision"] == Decision.ISSUE.value)]
        return {"warehouse": result, "trace": trace,
                "evidence": _merge(state.get("evidence", []), result.get("evidence", [])),
                "warnings": _merge(state.get("warnings", []), result.get("warnings", []))}

    def aggregate(state: SupervisorState):
        blocks = []
        for key in ("quote", "supply", "warehouse"):
            part = state.get(key)
            if part and part["decision"] == Decision.BLOCK.value:
                blocks.append(BlockReason(part["block_reason"]))
        warnings = list(state.get("warnings", []))
        if state.get("conflict"):
            blocks.append(BlockReason.TASK_CONFLICT)
            warnings.append(state["conflict"])
        decision = Decision.BLOCK if blocks else Decision.ISSUE
        quote = state.get("quote")
        evidence = list(state.get("evidence", []))
        if state["intent"] == "mixed" and blocks:
            evidence = [item for item in evidence if not item.startswith("时效 ")]
            quote = QuoteResult(
                inquiry_id=quote["inquiry_id"], decision=decision, block_reason=blocks[0],
                warnings=warnings, evidence=evidence,
            ).model_dump()
        output = SupervisorOutput(
            request_id=state["request"].get("request_id", "unknown"),
            intent=state["intent"],
            decision=decision,
            block_reason=blocks[0] if blocks else BlockReason.NONE,
            quote=quote,
            warehouse=state.get("warehouse"),
            supply=state.get("supply"),
            trace=list(state.get("trace", [])),
            evidence=evidence,
            warnings=warnings,
        )
        # This graph produces advice. The authenticated approval service owns business writes.
        update = {"decision": decision.value, "block_reason": output.block_reason.value,
                  "evidence": evidence, "warnings": warnings}
        if state["intent"] == "mixed":
            update["quote"] = quote

        return update

    def draft_proposal(state: SupervisorState):
        proposal = proposal_agent.invoke({"outcome": {
            "decision": state["decision"], "block_reason": state["block_reason"],
            "quote": state["quote"], "evidence": state["evidence"], "warnings": state["warnings"],
        }})["proposal"]
        trace = [*state["trace"],
                 AgentTrace(agent="supervisor", step="arbitration", summary=state["block_reason"],
                            ok=state["decision"] == Decision.ISSUE),
                 AgentTrace(agent="proposal", step="compose", summary=proposal["status"])]
        return {"proposal": proposal, "trace": trace}

    def final_review(state):
        quote=state["quote"]
        proposal=state["proposal"]
        if state["decision"]=="block":
            return {"review_result":{"role":"review","reason":state["block_reason"],
                    "findings":["上游已拦截"],"evidence":state["evidence"]}}
        review=review_agent.invoke({"review_input":{"quote":quote,"draft":quote,
            "proposal_text":proposal["text"],"carrier_id":state["supply"]["carrier_id"],
            "warehouse_ok":state["warehouse"]["decision"]=="issue","evidence":state["evidence"]}})["result"]
        trace=[*state["trace"],AgentTrace(agent="review",step="final_review",summary=review["reason"],ok=not review["findings"])]
        if not review["findings"]:
            return {"review_result":review,"trace":trace}
        evidence=[x for x in state["evidence"] if not x.startswith("时效 ")]
        blocked=QuoteResult(inquiry_id=quote["inquiry_id"],decision="block",block_reason="REVIEW_REJECTED",
                            evidence=evidence,warnings=review["findings"]).model_dump()
        proposal=dict(proposal,status="待确认",text="待确认。"+"；".join(review["findings"]),evidence=evidence)
        return {"decision":"block","block_reason":"REVIEW_REJECTED","review_result":review,
                "proposal":proposal,"quote":blocked,"evidence":evidence,"trace":trace,"warnings":review["findings"]}

    workflow = StateGraph(SupervisorState)
    workflow.add_node("work_order",run_work)
    workflow.add_node("intake",read_inquiry)
    workflow.add_edge("work_order",END)
    workflow.add_edge("intake","run_quote")
    workflow.add_node("route", route)
    workflow.add_node("run_quote", run_quote)
    workflow.add_node("run_supply", run_supply)
    workflow.add_node("bind_dispatch", bind_dispatch)
    workflow.add_node("draft_proposal", draft_proposal)
    workflow.add_node("run_warehouse", run_warehouse)
    workflow.add_node("aggregate", aggregate)

    workflow.add_edge(START, "route")
    workflow.add_conditional_edges("route", lambda s: s["intent"], {
        "quote": "run_quote",
        "mixed": "intake",
        "work": "work_order",
        "warehouse": "run_warehouse",
        "supply": "run_supply",
    })
    workflow.add_conditional_edges("run_quote",
        lambda s: "bind" if s["intent"] == "mixed" and s["quote"]["decision"] == Decision.ISSUE else "done",
        {"bind": "bind_dispatch", "done": "aggregate"})
    workflow.add_conditional_edges("bind_dispatch", lambda s: "stop" if s.get("conflict") else "continue",
                                   {"stop": "aggregate", "continue": "run_supply"})
    workflow.add_conditional_edges("run_supply", lambda s: "mixed" if s["intent"] == "mixed" else "done",
                                   {"mixed": "run_warehouse", "done": "aggregate"})
    workflow.add_edge("run_warehouse", "aggregate")
    workflow.add_conditional_edges("aggregate", lambda s: "draft" if s["intent"] == "mixed" else "done",
                                   {"draft": "draft_proposal", "done": END})
    workflow.add_node("final_review",final_review)
    workflow.add_edge("draft_proposal", "final_review")
    workflow.add_edge("final_review", END)
    return workflow.compile(checkpointer=checkpointer)


def _merge(left: list[str], right: list[str]) -> list[str]:
    seen = list(left)
    for item in right:
        if item not in seen:
            seen.append(item)
    return seen
