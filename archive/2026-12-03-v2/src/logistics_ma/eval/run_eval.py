"""Evaluation harness.

Runs the same frozen datasets through two systems:

* the legacy single-agent baseline, kept only as an evaluation control
* the multi-agent system (supervisor + supply + warehouse + quote)

Three metrics are produced, each with an explicit denominator:

* quote_amount      amount matches the independent reference to the fen
* exception_block   cases that must be refused are refused
* evidence_chain    every issued result carries a complete, existing reference chain

Nothing here writes a number by hand. Every value in the report is counted.
"""

from __future__ import annotations

import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from ..agents.legacy import run_legacy
from ..agents.quote import build_quote_agent
from ..agents.supply import build_supply_agent
from ..agents.supervisor import build_supervisor
from ..agents.warehouse import build_warehouse_agent
from ..config import DATA_SEED, EVAL_DIR, GENERATED_DIR, PROJECT_ROOT
from ..graph_kg import KnowledgeGraph
from ..schemas import Decision
from ..store import open_store


def load_jsonl(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def build_indexes() -> dict:
    cards = json.loads((GENERATED_DIR / "rate_cards.json").read_text(encoding="utf-8"))
    lanes = json.loads((GENERATED_DIR / "lanes.json").read_text(encoding="utf-8"))
    carriers = json.loads((GENERATED_DIR / "carriers.json").read_text(encoding="utf-8"))
    warehouses = json.loads((GENERATED_DIR / "warehouses.json").read_text(encoding="utf-8"))
    skus = json.loads((GENERATED_DIR / "skus.json").read_text(encoding="utf-8"))
    return {
        "合同": {c["contract_id"] for c in cards},
        "线路": {l["lane_id"] for l in lanes},
        "承运商": {c["carrier_id"] for c in carriers},
        "仓库": {w["warehouse_id"] for w in warehouses},
        "库位": {b["bin_id"] for w in warehouses for b in w["bins"]},
        "库存": {s["sku_id"] for s in skus},
        "时效": None,
        "剩余运力": None,
    }


def token_of(prefix: str, evidence: list[str]) -> str | None:
    for item in evidence:
        if item.startswith(prefix + " "):
            rest = item[len(prefix) + 1:].strip()
            return rest.split(" ")[0] if rest else None
    return None


def evidence_chain_ok(case: dict, result: dict, indexes: dict) -> bool:
    if result.get("decision") != Decision.ISSUE.value:
        return False
    evidence = result.get("evidence", [])
    for prefix in case["ref_prefixes"]:
        token = token_of(prefix, evidence)
        if not token:
            return False
        valid = indexes[prefix]
        if valid is not None and token not in valid:
            return False
    return True


def run_quote_metric(cases, supervisor, graph_kg, indexes):
    baseline_correct = 0
    system_correct = 0
    baseline_latency = []
    system_latency = []
    failures = []

    for case in cases:
        request = {"request_id": case["case_id"], "inquiry": case["inquiry"]}

        start = time.perf_counter()
        legacy = run_legacy(graph_kg, request)
        baseline_latency.append((time.perf_counter() - start) * 1000)
        if legacy["decision"] == Decision.ISSUE.value and \
                legacy["quote"]["total_cents"] == case["expected_total_cents"]:
            baseline_correct += 1

        start = time.perf_counter()
        output = supervisor.invoke({"request": request})
        system_latency.append((time.perf_counter() - start) * 1000)
        quote = output.get("quote")
        if quote and quote["decision"] == Decision.ISSUE.value and \
                quote["total_cents"] == case["expected_total_cents"]:
            system_correct += 1
        elif len(failures) < 10:
            failures.append({
                "case_id": case["case_id"],
                "expected": case["expected_total_cents"],
                "got": None if not quote else quote.get("total_cents"),
                "decision": None if not quote else quote["decision"],
            })

    return {
        "baseline": {"correct": baseline_correct, "total": len(cases)},
        "multi_agent": {"correct": system_correct, "total": len(cases)},
        "latency_ms": {"baseline_p50": round(statistics.median(baseline_latency), 2),
                       "multi_agent_p50": round(statistics.median(system_latency), 2)},
        "sample_failures": failures,
    }


def run_exception_metric(cases, controls, supervisor, graph_kg):
    baseline_wrong_issue = 0
    system_wrong_issue = 0
    system_reason_hit = 0
    by_kind: dict[str, dict] = {}

    for case in cases:
        payload = case["payload"]
        request = {"request_id": case["case_id"], **payload}

        legacy = run_legacy(graph_kg, request)
        if legacy["decision"] == Decision.ISSUE.value:
            baseline_wrong_issue += 1

        output = supervisor.invoke({"request": request})
        issued = output["decision"] == Decision.ISSUE.value
        if issued:
            system_wrong_issue += 1
        if output["block_reason"] == case["expect_block_reason"]:
            system_reason_hit += 1

        bucket = by_kind.setdefault(case["kind"], {"total": 0, "baseline_wrong": 0, "system_wrong": 0})
        bucket["total"] += 1
        if legacy["decision"] == Decision.ISSUE.value:
            bucket["baseline_wrong"] += 1
        if issued:
            bucket["system_wrong"] += 1

    baseline_false_block = 0
    system_false_block = 0
    for case in controls:
        request = {"request_id": case["case_id"], **case["payload"]}
        if run_legacy(graph_kg, request)["decision"] == Decision.BLOCK.value:
            baseline_false_block += 1
        if supervisor.invoke({"request": request})["decision"] == Decision.BLOCK.value:
            system_false_block += 1

    return {
        "baseline": {"wrong_issue": baseline_wrong_issue, "total": len(cases)},
        "multi_agent": {"wrong_issue": system_wrong_issue, "total": len(cases),
                        "reason_hit": system_reason_hit},
        "controls": {"baseline_false_block": baseline_false_block,
                     "multi_agent_false_block": system_false_block,
                     "total": len(controls)},
        "by_kind": by_kind,
    }


def run_evidence_metric(cases, supervisor, graph_kg, indexes):
    baseline_ok = 0
    system_ok = 0
    by_domain: dict[str, dict] = {}

    for case in cases:
        if case["domain"] == "quote":
            request = {"request_id": case["case_id"], "inquiry": case["inquiry"]}
        else:
            request = {"request_id": case["case_id"], "task": case["task"]}

        legacy = run_legacy(graph_kg, request)
        legacy_ok = evidence_chain_ok(case, legacy, indexes)
        if legacy_ok:
            baseline_ok += 1

        output = supervisor.invoke({"request": request})
        flat = {
            "decision": output["decision"],
            "evidence": output.get("evidence", []),
        }
        system_ok_case = evidence_chain_ok(case, flat, indexes)
        if system_ok_case:
            system_ok += 1

        bucket = by_domain.setdefault(case["domain"], {"total": 0, "baseline_ok": 0, "system_ok": 0})
        bucket["total"] += 1
        bucket["baseline_ok"] += int(legacy_ok)
        bucket["system_ok"] += int(system_ok_case)

    return {
        "baseline": {"ok": baseline_ok, "total": len(cases)},
        "multi_agent": {"ok": system_ok, "total": len(cases)},
        "by_domain": by_domain,
    }


def main() -> dict:
    graph_kg = KnowledgeGraph.from_files()
    store = open_store()

    agents = {
        "quote": build_quote_agent(graph_kg),
        "warehouse": build_warehouse_agent(graph_kg, store),
        "supply": build_supply_agent(graph_kg, store),
    }
    supervisor = build_supervisor(graph_kg, store, agents)

    indexes = build_indexes()
    quote_cases = load_jsonl(EVAL_DIR / "quote_cases.jsonl")
    exception_cases = load_jsonl(EVAL_DIR / "exception_cases.jsonl")
    controls = load_jsonl(EVAL_DIR / "exception_controls.jsonl")
    evidence_cases = load_jsonl(EVAL_DIR / "evidence_cases.jsonl")

    started = time.perf_counter()
    quote_metric = run_quote_metric(quote_cases, supervisor, graph_kg, indexes)
    exception_metric = run_exception_metric(exception_cases, controls, supervisor, graph_kg)
    evidence_metric = run_evidence_metric(evidence_cases, supervisor, graph_kg, indexes)
    elapsed = round(time.perf_counter() - started, 2)

    report = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "seed": DATA_SEED,
        "execution_mode": "rules",
        "model_endpoint_configured": False,
        "store_backend": store.backend,
        "graph_backend": "pyoxigraph",
        "elapsed_seconds": elapsed,
        "denominators": {
            "quote_cases": len(quote_cases),
            "exception_cases": len(exception_cases),
            "exception_controls": len(controls),
            "evidence_cases": len(evidence_cases),
        },
        "metrics": {
            "quote_amount": quote_metric,
            "exception_block": exception_metric,
            "evidence_chain": evidence_metric,
        },
    }

    out = PROJECT_ROOT / "data" / "eval" / "report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    store.close()
    return report


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False, indent=2))
