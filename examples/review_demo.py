"""Replay all three business domains against synthetic data in memory."""

import json
from logistics_ma import config
from logistics_ma.demo import demo_request
from logistics_ma.graph_kg import KnowledgeGraph
from logistics_ma.store import SqliteStore
from logistics_ma.service import runtime


def main():
    config.AI_BASE_URL = ""
    graph = KnowledgeGraph.from_files()
    store = SqliteStore(":memory:").load()
    try:
        sup = runtime(graph, store)
        for label, task in [
            ("需求上调", {"operation": "forecast", "job_id": "WK0009"}),
            ("设备争用", {"operation": "dispatch", "job_id": "WK0007"}),
            ("方案复核", {"operation": "review", "job_id": "WK0008"}),
        ]:
            state = sup.invoke({"request": {"task": task}})
            print(
                label,
                json.dumps(
                    {
                        k: state[k]
                        for k in (
                            "decision",
                            "block_reason",
                            "steps",
                            "plan",
                            "evidence",
                        )
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        for scenario in ("ready", "stock", "capacity", "cutoff"):
            state = sup.invoke({"request": demo_request(scenario)})
            print(scenario, state["proposal"]["text"])
            print("参与决策", [(r.agent, r.summary) for r in state["trace"]])
        mixed = demo_request("ready")
        mixed.pop("inquiry")
        mixed["text"] = (
            "宝鸡到临汾，10件，494.3公斤，1.516立方米，不提货，需送货，2026-12-05"
        )
        state = sup.invoke({"request": mixed})
        print(
            "文本询价", state["intake_result"]["model_mode"], state["proposal"]["text"]
        )
    finally:
        store.close()


if __name__ == "__main__":
    main()
