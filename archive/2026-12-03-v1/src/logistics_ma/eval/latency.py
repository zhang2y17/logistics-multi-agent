"""Supplemental timing run. Keeps the frozen scorer and its report format intact."""

import json
import math
import statistics
import time

from .run_eval import load_jsonl
from ..agents.legacy import run_legacy
from ..agents.quote import build_quote_agent
from ..agents.supply import build_supply_agent
from ..agents.supervisor import build_supervisor
from ..agents.warehouse import build_warehouse_agent
from ..config import EVAL_DIR
from ..graph_kg import KnowledgeGraph
from ..store import SqliteStore


def main():
    graph = KnowledgeGraph.from_files()
    # Include the synchronous SQLite decision write, as in the original evaluator.
    store = SqliteStore(EVAL_DIR / "timing.db").load()
    try:
        supervisor = build_supervisor(graph, store, {
            "quote": build_quote_agent(graph), "supply": build_supply_agent(graph, store),
            "warehouse": build_warehouse_agent(graph, store),
        })
        samples = {"baseline": [], "multi_agent": []}
        for case in load_jsonl(EVAL_DIR / "quote_cases.jsonl"):
            request = {"request_id": case["case_id"], "inquiry": case["inquiry"]}
            start = time.perf_counter_ns()
            run_legacy(graph, request)
            samples["baseline"].append((time.perf_counter_ns() - start) / 1e6)
            start = time.perf_counter_ns()
            supervisor.invoke({"request": request})
            samples["multi_agent"].append((time.perf_counter_ns() - start) / 1e6)
        report = {"scope": "quote_cases; rules; SQLite; no model; graph initialization excluded",
                  "unit": "ms", "p95_method": "nearest rank"}
        for key, values in samples.items():
            report[key] = {"n": len(values), "p50": round(statistics.median(values), 2),
                           "p95": round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 2)}
        print(json.dumps(report, indent=2))
    finally:
        store.close()


if __name__ == "__main__":
    main()
