"""Supply chain coordination agent (frame 4).

Owns carrier capacity on a lane and a ship date. The quote agent depends on
this agent before it may promise a delivery date, which is the cross-agent
contract that a single-agent workflow cannot express.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..schemas import BlockReason, Decision, SupplyResult, SupplyTask


class SupplyState(TypedDict, total=False):
    task: dict
    task_obj: SupplyTask
    candidates: list
    chosen: str
    remaining: int
    result: dict
    block: str
    warnings: list
    evidence: list


def build_logistics_agent(graph_kg, store):
    workflow = StateGraph(SupplyState)
    def parse(state: SupplyState):
        try:
            task = SupplyTask.model_validate(state["task"])
        except Exception as exc:
            return {"block": BlockReason.NO_LANE.value,
                    "warnings": [f"运力任务字段不合法：{exc}"]}
        return {"task_obj": task, "warnings": []}

    def resolve(state: SupplyState):
        task = state["task_obj"]
        carriers = graph_kg.carriers_for_lane(task.lane_id, task.ship_date, task.required_days)
        if task.carrier_id:
            carriers = [c for c in carriers if c == task.carrier_id]
        if not carriers:
            return {"block": BlockReason.NO_LANE.value,
                    "warnings": [f"线路 {task.lane_id} 无签约承运商"]}

        candidates = []
        for carrier_id in carriers:
            row = store.capacity(carrier_id, task.ship_date)
            if row is None:
                continue
            remaining = row[0] - row[1]
            candidates.append({"carrier_id": carrier_id, "capacity_kg": row[0],
                               "used_kg": row[1], "remaining_kg": remaining})
        if not candidates:
            return {"block": BlockReason.CAPACITY_SHORT.value,
                    "warnings": [f"{task.ship_date} 无可用运力记录"]}
        return {"candidates": candidates}

    def assign(state: SupplyState):
        task = state["task_obj"]
        usable = [c for c in state["candidates"] if c["remaining_kg"] >= task.weight_kg]
        if not usable:
            best = max(c["remaining_kg"] for c in state["candidates"])
            return {"block": BlockReason.CAPACITY_SHORT.value,
                    "warnings": [f"需 {task.weight_kg:g} kg，当日最大剩余运力 {best} kg"],
                    "evidence": [f"线路 {task.lane_id}", f"运力日期 {task.ship_date}", f"剩余运力 {best} kg"]}
        usable.sort(key=lambda c: (-c["remaining_kg"], c["carrier_id"]))
        chosen = usable[0]
        return {"chosen": chosen["carrier_id"], "remaining": chosen["remaining_kg"]}

    def compose(state: SupplyState):
        task = state["task_obj"]
        evidence = [
            f"承运商 {state['chosen']}",
            f"线路 {task.lane_id}",
            f"剩余运力 {state['remaining']} kg",
        ]
        result = SupplyResult(
            task_id=task.task_id,
            decision=Decision.ISSUE,
            carrier_id=state["chosen"],
            remaining_capacity_kg=state["remaining"],
            warnings=list(state.get("warnings", [])),
            evidence=evidence,
        )
        return {"result": result.model_dump(), "evidence": evidence}

    def blocked(state: SupplyState):
        task = state.get("task_obj")
        result = SupplyResult(
            task_id=task.task_id if task else state.get("task", {}).get("task_id", "unknown"),
            decision=Decision.BLOCK,
            block_reason=BlockReason(state["block"]),
            warnings=list(state.get("warnings", [])),
            evidence=list(state.get("evidence", [])),
        )
        return {"result": result.model_dump(), "evidence": result.evidence}

    workflow.add_node("parse", parse)
    workflow.add_node("resolve", resolve)
    workflow.add_node("assign", assign)
    workflow.add_node("compose", compose)
    workflow.add_node("blocked", blocked)

    workflow.add_edge(START, "parse")
    workflow.add_conditional_edges("parse", lambda s: "block" if s.get("block") else "resolve",
                                   {"block": "blocked", "resolve": "resolve"})
    workflow.add_conditional_edges("resolve", lambda s: "block" if s.get("block") else "assign",
                                   {"block": "blocked", "assign": "assign"})
    workflow.add_conditional_edges("assign", lambda s: "block" if s.get("block") else "compose",
                                   {"block": "blocked", "compose": "compose"})
    workflow.add_edge("compose", END)
    workflow.add_edge("blocked", END)
    return workflow.compile()


build_supply_agent = build_logistics_agent
