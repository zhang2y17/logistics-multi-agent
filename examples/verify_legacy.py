"""Replay the original 240 exception requests against the archived business snapshot."""

import json
from logistics_ma.config import PROJECT_ROOT
from logistics_ma.eval.run_eval import load_jsonl, run_exception_metric
from logistics_ma.graph_kg import KnowledgeGraph
from logistics_ma.service import runtime
from logistics_ma.store import SqliteStore


def main():
    base = PROJECT_ROOT / "archive/2026-12-03-v1/data"
    original = json.loads((base / "eval/report.json").read_text(encoding="utf-8"))
    cases = load_jsonl(base / "eval/exception_cases.jsonl")
    controls = load_jsonl(base / "eval/exception_controls.jsonl")
    kg = KnowledgeGraph.from_files(base / "generated")
    db = SqliteStore(":memory:").load(base / "generated")
    try:
        supervisor = runtime(kg, db)
        metric = run_exception_metric(cases, controls, supervisor, kg)
        details = []
        for c in cases:
            if c["case_id"] in ("EX00221", "EX00226"):
                result = supervisor.invoke(
                    {"request": dict(request_id=c["case_id"], **c["payload"])}
                )
                details.append(
                    dict(
                        case_id=c["case_id"],
                        expected=c["expect_block_reason"],
                        previous="STOCK_SHORT",
                        actual=result["block_reason"],
                        facts=result["warnings"],
                    )
                )
        return dict(
            original_reason_hit=original["metrics"]["exception_block"]["multi_agent"][
                "reason_hit"
            ],
            replayed=metric,
            details=details,
            rule="硬性时间窗已冲突时，即使即时补足库存也无法满足时间要求，主因取截单，保留库存不足依据。",
        )
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
