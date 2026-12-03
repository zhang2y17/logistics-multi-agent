"""Read-only shift and forecast decisions. Each result names the source rows it used."""

from decimal import Decimal
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from pydantic import BaseModel, Field


class JobInput(BaseModel):
    job_id: str = Field(pattern=r"^WK\d{4}$")
    operation: str
    demand_qty: int | None = Field(default=None, gt=0)


class Facts(BaseModel):
    job_id: str
    order: dict
    records: dict[str, dict]
    on_hand: int = Field(ge=0)
    unit_weight: float = Field(gt=0)
    prior: dict[str, int] = Field(default_factory=dict)


class Advice(BaseModel):
    role: str
    quantities: dict[str, int] = Field(default_factory=dict)
    reason: str = "NONE"
    evidence: list[str] = Field(min_length=1)
    allocation: list[dict] = Field(default_factory=list)


class RoleState(TypedDict, total=False):
    facts: dict
    advice: dict


def role_graph(graph, role, source, decide):
    def assess(state):
        facts = Facts.model_validate(state["facts"])
        values = decide(facts)
        result = Advice(
            role=role, evidence=[f"{name}/{facts.job_id}" for name in source], **values
        )
        return {"advice": result.model_dump()}

    graph.add_node("assess", assess)
    graph.add_edge(START, "assess")
    graph.add_edge("assess", END)
    return graph.compile(name=role)


def build_inventory_agent():
    graph = StateGraph(RoleState)

    def inventory(f):
        hold = f.records["inventory_holds"]
        net = 0 if hold["frozen"] else max(0, f.on_hand - hold["reserved_qty"])
        gap = max(0, f.order["demand_qty"] - net)
        return dict(
            quantities=dict(available_qty=net, gap_qty=gap),
            reason="INVENTORY_FROZEN" if hold["frozen"] else "NONE",
        )

    return role_graph(graph, "inventory", ["work_orders", "inventory_holds"], inventory)


def build_purchase_agent():
    graph = StateGraph(RoleState)

    def purchase(f):
        gap = f.prior["gap_qty"]
        qty = min(gap, f.records["purchase_orders"]["supplier_available"])
        return dict(
            quantities=dict(purchase_qty=qty),
            reason="PURCHASE_GAP" if qty < gap else "NONE",
        )

    return role_graph(graph, "purchase", ["purchase_orders"], purchase)


def build_production_plan_agent():
    graph = StateGraph(RoleState)

    def production(f):
        plan = f.records["production_plans"]
        available = max(0, plan["shift_capacity"] - plan["committed_qty"])
        qty = min(available, f.prior["purchase_qty"])
        return dict(
            quantities=dict(produce_qty=qty, shift_free=available),
            reason="PRODUCTION_CONFLICT" if qty < f.prior["purchase_qty"] else "NONE",
        )

    return role_graph(graph, "production_plan", ["production_plans"], production)


def build_picking_agent():
    graph = StateGraph(RoleState)

    def picking(f):
        path = f.records["picking_routes"]
        amount = path["requested_qty"]
        open_path = path["path_open"] and path["source_bin"] == f.order["bin_id"]
        holds = f.records["inventory_holds"]
        if holds["frozen"]:
            reason = "INVENTORY_FROZEN"
        elif not open_path:
            reason = "PICK_PATH_BLOCKED"
        else:
            reason = (
                "STOCK_SHORT"
                if amount > max(0, f.on_hand - holds["reserved_qty"])
                else "NONE"
            )
        return dict(
            quantities=dict(pick_qty=amount if reason == "NONE" else 0), reason=reason
        )

    return role_graph(graph, "picking", ["picking_routes", "work_orders"], picking)


def build_replenishment_agent():
    graph = StateGraph(RoleState)

    def replenish(f):
        row = f.records["replenishments"]
        gap = max(0, row["target_qty"] - row["pick_face_qty"])
        qty = min(row["reserve_qty"], gap)
        return dict(
            quantities=dict(replenish_qty=qty, missing_qty=gap - qty),
            reason="REPLENISH_SHORT" if qty < gap else "NONE",
        )

    return role_graph(graph, "replenishment", ["replenishments"], replenish)


def build_cycle_count_agent():
    graph = StateGraph(RoleState)

    def count(f):
        row = f.records["cycle_counts"]
        delta = row["observed_qty"] - f.on_hand
        return dict(
            quantities=dict(book_qty=f.on_hand, variance=delta),
            reason="COUNT_VARIANCE" if abs(delta) > row["tolerance"] else "NONE",
        )

    return role_graph(graph, "cycle_count", ["cycle_counts", "work_orders"], count)


def device_dispatch(resources, start, end, reservations=()):
    """Simulated shift allocation. Half-open intervals allow back-to-back assignments."""
    chosen = []
    for kind in ("operator", "forklift", "AGV"):
        for r in sorted(resources, key=lambda r: r["resource_id"]):
            if r["kind"] != kind:
                continue
            busy = r["bookings"] + [
                [b["start"], b["end"]]
                for b in reservations
                if b["resource_id"] == r["resource_id"]
            ]
            if not any(a < end and start < b for a, b in busy):
                chosen.append(dict(resource_id=r["resource_id"], start=start, end=end))
                break
        else:
            return []
    return chosen


def build_warehouse_dispatch_agent():
    graph = StateGraph(RoleState)

    def dispatch(f):
        slots = device_dispatch(
            f.records["devices"]["resources"],
            f.order["from_hour"],
            f.order["to_hour"],
            f.records["devices"].get("assigned", []),
        )
        return dict(allocation=slots, reason="NONE" if slots else "DEVICE_CONFLICT")

    return role_graph(graph, "warehouse_dispatch", ["devices", "work_orders"], dispatch)


class WorkCoordinator:
    def __init__(self, kg, store, logistics, quote, review):
        self.kg, self.store = kg, store
        self.logistics, self.quote, self.review = logistics, quote, review
        from .warehouse import build_inbound_agent

        self.inbound = build_inbound_agent(kg, store)
        self.roles = dict(
            inventory=build_inventory_agent(),
            purchase=build_purchase_agent(),
            production_plan=build_production_plan_agent(),
            pick=build_picking_agent(),
            replenish=build_replenishment_agent(),
            count=build_cycle_count_agent(),
            dispatch=build_warehouse_dispatch_agent(),
        )

    def invoke(self, task, reservations=()):
        job = JobInput.model_validate(task)
        records = self.kg.work_records(job.job_id)
        if "work_orders" not in records:
            raise ValueError("工单不存在")
        order = dict(records["work_orders"])
        if job.demand_qty is not None:
            order["demand_qty"] = job.demand_qty
        stock = self.store.inventory(order["warehouse_id"], order["sku_id"])
        weight = self.kg.sku(order["sku_id"])["unit_weight_kg"]
        records["devices"]["assigned"] = list(reservations)
        facts = Facts(
            job_id=job.job_id,
            order=order,
            records=records,
            on_hand=stock[1] if stock else 0,
            unit_weight=weight,
        )
        trace = []
        reason = "NONE"
        steps = {
            "forecast": ["inventory", "purchase", "production_plan"],
            "pick": ["pick", "dispatch"],
            "inbound": ["dispatch"],
            "replenish": ["replenish", "dispatch"],
            "count": ["count", "dispatch"],
            "dispatch": ["dispatch"],
            "review": [],
        }
        if job.operation not in steps:
            raise ValueError("不支持的工单操作")
        if job.operation == "inbound":
            payload = dict(
                task_id=job.job_id,
                warehouse_id=order["warehouse_id"],
                sku_id=order["sku_id"],
                qty=order["demand_qty"],
                direction="inbound",
                ship_date=order["ship_date"],
            )
            inbound = self.inbound.invoke({"task": payload})["result"]
            reason = inbound["block_reason"]
            trace.append(
                dict(role="inbound", reason=reason, evidence=inbound["evidence"])
            )
        for role in steps[job.operation] if reason == "NONE" else []:
            result = self.roles[role].invoke({"facts": facts.model_dump()})["advice"]
            trace.append(result)
            facts.prior.update(result["quantities"])
            if result["reason"] != "NONE":
                reason = result["reason"]
                if job.operation != "forecast" or reason == "INVENTORY_FROZEN":
                    break
        if job.operation == "forecast":
            planned = min(
                order["demand_qty"],
                facts.prior["available_qty"] + facts.prior.get("produce_qty", 0),
            )
            free = 0
            extra_capacity_kg = 0
            if planned:
                freight = dict(
                    task_id=job.job_id,
                    lane_id=order["lane_id"],
                    carrier_id=order["carrier_id"],
                    ship_date=order["ship_date"],
                    weight_kg=planned * weight,
                )
                freight_result = self.logistics.invoke({"task": freight})["result"]
                trace.append(
                    dict(
                        role="logistics",
                        reason=freight_result["block_reason"],
                        evidence=freight_result["evidence"],
                    )
                )
                if freight_result["decision"] == "issue":
                    free = planned
                else:
                    cap = self.store.capacity(order["carrier_id"], order["ship_date"])
                    if freight_result["block_reason"] == "CAPACITY_SHORT" and cap:
                        remaining = max(0, cap[0] - cap[1])
                        free = min(
                            planned, int(Decimal(remaining) // Decimal(str(weight)))
                        )
                    extra_capacity_kg = int(
                        (
                            Decimal(planned - free) * Decimal(str(weight))
                        ).to_integral_value(rounding="ROUND_CEILING")
                    )
                    if reason == "NONE":
                        reason = freight_result["block_reason"]
            facts.prior.update(
                demand_qty=order["demand_qty"],
                forecast_before=order["forecast_before"],
                ship_qty=free,
                unmet_qty=order["demand_qty"] - free,
                extra_transport_kg=extra_capacity_kg,
                extra_purchase_qty=max(
                    0, facts.prior["gap_qty"] - facts.prior.get("purchase_qty", 0)
                ),
                extra_shift_qty=max(
                    0,
                    facts.prior.get("purchase_qty", 0)
                    - facts.prior.get("produce_qty", 0),
                ),
            )
        if job.operation == "review":
            quote = self.quote.invoke({"inquiry": order["inquiry"]})["result"]
            review = self.review.invoke(
                {
                    "review_input": {
                        "quote": quote,
                        "draft": records["drafts"],
                        "evidence": [f"drafts/{job.job_id}"],
                    }
                }
            )["result"]
            trace.append(review)
            reason = review["reason"]
        return dict(
            decision="issue" if reason == "NONE" else "block",
            block_reason=reason,
            plan=facts.prior,
            steps=trace,
            evidence=[s for row in trace for s in row["evidence"]],
        )
