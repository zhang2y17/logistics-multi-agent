"""Warehouse operations agent (frame 5).

Handles inbound bin allocation, outbound stock and cut-off checks, and emits a
bin-level evidence chain. Bin geometry comes from the RDF graph; stock levels
come from the operational database.
"""

from __future__ import annotations

from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..schemas import BlockReason, Decision, WarehouseResult, WarehouseTask


class WarehouseState(TypedDict, total=False):
    task: dict
    task_obj: WarehouseTask
    sku: dict
    bins: list
    stock: tuple
    bin_id: str
    result: dict
    block: str
    warnings: list
    evidence: list


def build_inbound_agent(graph_kg, store):
    workflow = StateGraph(WarehouseState)
    def assign(state):
        task = WarehouseTask.model_validate(state["task"])
        if task.direction != "inbound":
            raise ValueError("入库任务方向错误")
        try:
            sku = graph_kg.sku(task.sku_id)
            required = round(task.qty * sku["unit_volume_m3"], 4)
            bins = [(round(b["capacity_m3"]-b["used_m3"],4),b["bin_id"])
                    for b in graph_kg.bins(task.warehouse_id)]
            suitable = [b for b in bins if b[0] >= required]
        except KeyError:
            suitable = []
        chosen = min(suitable)[1] if suitable else None
        result = WarehouseResult(task_id=task.task_id, decision="issue" if chosen else "block",
                block_reason="NONE" if chosen else "BIN_UNAVAILABLE", bin_id=chosen,
                allocated_qty=task.qty if chosen else 0, warnings=[] if chosen else ["货品资料或库位空间不足"],
                evidence=[f"仓库 {task.warehouse_id}", f"入库 {task.sku_id} 共 {task.qty} 件"]+
                         ([f"库位 {chosen}"] if chosen else []))
        return {"result":result.model_dump()}
    workflow.add_node("assign",assign)
    workflow.add_edge(START,"assign")
    workflow.add_edge("assign",END)
    return workflow.compile()


def build_warehouse_agent(graph_kg, store):
    inbound = build_inbound_agent(graph_kg, store)
    def parse(state: WarehouseState):
        try:
            task = WarehouseTask.model_validate(state["task"])
        except ValueError:
            return {"block": BlockReason.BIN_UNAVAILABLE.value,
                    "warnings": ["请核对仓库、SKU、数量、方向和发运日期。"]}
        return {"task_obj": task, "warnings": []}

    def load(state: WarehouseState):
        task = state["task_obj"]
        try:
            sku = graph_kg.sku(task.sku_id)
        except KeyError:
            return {"block": BlockReason.BIN_UNAVAILABLE.value,
                    "warnings": ["库存目录中没有该 SKU，请核对货品。"]}
        return {"sku": sku, "bins": graph_kg.bins(task.warehouse_id)}

    def check(state: WarehouseState):
        task = state["task_obj"]
        warnings: list[str] = []

        if task.direction == "stocktake":
            stock = store.inventory(task.warehouse_id, task.sku_id)
            if stock is None:
                return {"block": BlockReason.STOCKTAKE_MISMATCH.value,
                        "warnings": ["该仓库没有此 SKU 的库存记录。"]}
            evidence = [f"仓库 {task.warehouse_id}", f"库位 {stock[0]}", f"库存 {task.sku_id} 账面 {stock[1]}",
                        f"盘点 实盘 {task.qty}"]
            if task.qty != stock[1]:
                return {"block": BlockReason.STOCKTAKE_MISMATCH.value,
                        "warnings": [f"账面 {stock[1]} 件，实盘 {task.qty} 件，需复核。"], "evidence": evidence}
            return {"bin_id": stock[0], "evidence": evidence}

        if task.direction == "outbound":
            stock = store.inventory(task.warehouse_id, task.sku_id)
            available = stock[1] if stock else 0
            if available < task.qty:
                warnings.append(f"{task.sku_id} 可用库存 {available}，需求 {task.qty}")
            if not state["bins"]:
                return {"block": BlockReason.BIN_UNAVAILABLE.value, "warnings": ["仓库或库位资料缺失。"]}
            cutoff = graph_kg.warehouse_cutoff(task.warehouse_id)
            missed = task.required_before_hour is not None and task.required_before_hour < cutoff
            if missed:
                warnings.append(f"仓库截单时间 {cutoff} 点，要求 {task.required_before_hour} 点前发运，无法满足")
            if warnings:
                reason = BlockReason.CUTOFF_MISSED if missed else BlockReason.STOCK_SHORT
                return {"block": reason.value, "stock": stock, "warnings": warnings,
                        "evidence": [f"仓库 {task.warehouse_id}", f"库存 {task.sku_id} 可用 {available}",
                                     f"截单 {cutoff} 点"]}
            return {"stock": stock, "bin_id": stock[0], "warnings": warnings}

        return {"warnings": warnings}

    def compose(state: WarehouseState):
        task = state["task_obj"]
        if task.direction == "outbound":
            available = state["stock"][1]
            evidence = [
                f"仓库 {task.warehouse_id}",
                f"库位 {state['bin_id']}",
                f"库存 {task.sku_id} 可用 {available}",
            ]
        elif task.direction == "stocktake":
            evidence = state["evidence"]
        else:
            evidence = [
                f"仓库 {task.warehouse_id}",
                f"库位 {state['bin_id']}",
                f"入库 {task.sku_id} 共 {task.qty} 件",
            ]
        result = WarehouseResult(
            task_id=task.task_id,
            decision=Decision.ISSUE,
            bin_id=state["bin_id"],
            allocated_qty=0 if task.direction == "stocktake" else task.qty,
            warnings=list(state.get("warnings", [])),
            evidence=evidence,
        )
        return {"result": result.model_dump(), "evidence": evidence}

    def blocked(state: WarehouseState):
        task = state.get("task_obj")
        result = WarehouseResult(
            task_id=task.task_id if task else state.get("task", {}).get("task_id", "unknown"),
            decision=Decision.BLOCK,
            block_reason=BlockReason(state["block"]),
            warnings=list(state.get("warnings", [])),
            evidence=list(state.get("evidence", [])),
        )
        return {"result": result.model_dump(), "evidence": result.evidence}

    workflow = StateGraph(WarehouseState)
    workflow.add_node("parse", parse)
    workflow.add_node("load", load)
    workflow.add_node("check", check)
    workflow.add_node("compose", compose)
    workflow.add_node("blocked", blocked)

    workflow.add_node("inbound", inbound)
    workflow.add_edge("inbound",END)
    workflow.add_edge(START, "parse")
    workflow.add_conditional_edges("parse", lambda s: "block" if s.get("block") else ("inbound" if s["task_obj"].direction=="inbound" else "load"),
                                   {"block": "blocked", "load": "load","inbound":"inbound"})
    workflow.add_conditional_edges("load", lambda s: "block" if s.get("block") else "check",
                                   {"block": "blocked", "check": "check"})
    workflow.add_conditional_edges("check", lambda s: "block" if s.get("block") else "compose",
                                   {"block": "blocked", "compose": "compose"})
    workflow.add_edge("compose", END)
    workflow.add_edge("blocked", END)
    return workflow.compile()
