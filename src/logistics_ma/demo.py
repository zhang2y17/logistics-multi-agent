"""Replay a synthetic dispatch request against the frozen local snapshot."""

import argparse
import json

from . import config
from .agents.quote import build_quote_agent
from .agents.supply import build_supply_agent
from .agents.supervisor import build_supervisor
from .agents.warehouse import build_warehouse_agent
from .graph_kg import KnowledgeGraph
from .store import SqliteStore


def demo_request(scenario: str) -> dict:
    qty = 11 if scenario == "stock" else 10
    inquiry = {
        "inquiry_id": "DEMO-Q", "origin": "宝鸡", "destination": "临汾",
        "weight_kg": round(qty*49.43,2), "volume_m3": round(qty*0.1516,4),
        "pieces": qty, "pickup": False, "delivery": True, "quote_date": "2026-12-05",
    }
    task = {"task_id": "DEMO-T", "warehouse_id":"WH-BJ","sku_id":"SKU0024","qty":qty,"direction":"outbound"}
    if scenario == "capacity":
        task["ship_date"] = "2026-12-26"
    elif scenario == "cutoff":
        task["required_before_hour"] = 8
    elif scenario not in ("ready","stock"):
        raise ValueError(f"未知演示场景 {scenario}")
    return {"request_id": f"DEMO-{scenario}", "inquiry": inquiry, "task": task}


def main():
    parser = argparse.ArgumentParser(description="离线重放虚构仓配询价")
    parser.add_argument("--scenario", choices=["all", "ready", "stock", "capacity", "cutoff"], default="all")
    args = parser.parse_args()
    config.AI_BASE_URL = ""  # The offline demo always renders the rules version.
    graph = KnowledgeGraph.from_files()
    store = SqliteStore(":memory:").load()
    try:
        agents = {"quote": build_quote_agent(graph), "warehouse": build_warehouse_agent(graph, store),
                  "supply": build_supply_agent(graph, store)}
        supervisor = build_supervisor(graph, store, agents)
        scenarios = ["ready", "stock", "capacity", "cutoff"] if args.scenario == "all" else [args.scenario]
        for scenario in scenarios:
            state = supervisor.invoke({"request": demo_request(scenario)})
            print(json.dumps({"虚构演示": scenario, "节点": [row.model_dump() for row in state["trace"]],
                              "仲裁原因": state["block_reason"], "方案": state["proposal"]}, ensure_ascii=False, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
