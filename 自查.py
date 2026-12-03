"""Three independent passes over real release evidence. Returns nonzero on any failure."""

import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EVAL = ROOT / "data/eval"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check():
    result = {}

    def record(name, ok):
        result[name] = bool(ok)

    gate = (ROOT / "验收门禁.py").read_text(encoding="utf-8")
    normalized = re.sub(
        r'EXPECTED_SELF_SHA\s*=\s*"[0-9a-f]*"', 'EXPECTED_SELF_SHA = "__SHA__"', gate
    )
    record(
        "红线-原门禁完整性",
        hashlib.sha256(normalized.encode()).hexdigest()
        == "644084e14584250a4eff63f3a7b65d41a26183bb1219f2820507bd328b9e4f84",
    )
    receipt = load(EVAL / "replay.json")
    report = load(EVAL / "report.json")
    raw = load(EVAL / "raw_report.json")
    record(
        "红线-原判分器",
        sha(ROOT / "src/logistics_ma/eval/run_eval.py")
        == receipt["evaluator_sha256"]
        == "5030746d546e906358bdb661aa1e944b29ae66cd1c22b621c8bcc68b33de3a6c",
    )
    record(
        "输入摘要",
        all(
            sha(ROOT / name) == h for name, h in receipt["frozen_inputs_sha256"].items()
        ),
    )
    record(
        "执行代码与测试摘要",
        all(sha(ROOT / name) == h for name, h in receipt["source_sha256"].items()),
    )
    record("报告保留原始成绩", all(report[k] == v for k, v in raw.items()))
    record(
        "模型边界-版本",
        all(
            (ROOT / "prompts" / (p + ".txt")).is_file()
            for p in receipt["prompt_version"].values()
        ),
    )
    executed = set(receipt["test_cases"])
    groups = {
        "方向4采购库存产能运力": "test_forecast_changes_all_dependent_quantities",
        "方向5并发排班": "test_two_simultaneous_jobs_cannot_share_devices",
        "方向6文本至复核": "test_text_to_review_chain",
        "跨Agent拦截": "test_can_price_but_cannot_dispatch",
        "分项复核": "test_review_cannot_issue_on_changed_draft",
        "库位库存工具只读": "test_all_queries_reference_snapshot",
        "PII脱敏与指令隔离": "test_untrusted_text_only_sends_allowed_fields",
        "幂等持久化": "test_idempotency_survives_reopen_and_rejects_changed_inputs",
        "熔断": "test_circuit_breaker_recovers",
        "备用模型": "test_backup_model_and_rule_fallback",
        "短缓存及断点恢复": "test_memory_cache_expiry_and_checkpoint",
        "HTTP审批和结构化错误": "test_local_http_advice_and_approval",
        "批量任务": "test_local_batch",
    }
    for item, case in groups.items():
        record(item, any("::" + case in t for t in executed))
    record("运行环境", load(EVAL / "runtime.json")["execution_mode"] == "rules")
    metrics = report["metrics"]
    exc = metrics["exception_block"]
    record(
        "三域-异常分母与主因",
        len(exc["by_kind"]) >= 15
        and exc["multi_agent"]["reason_hit"] == exc["multi_agent"]["total"] >= 500,
    )
    record(
        "三域-正反例",
        exc["multi_agent"]["wrong_issue"] == 0
        and exc["controls"]["multi_agent_false_block"] == 0,
    )
    record(
        "报价核对与证据链",
        metrics["quote_amount"]["multi_agent"]["correct"]
        == report["denominators"]["quote_cases"]
        >= 800
        and metrics["evidence_chain"]["multi_agent"]["ok"]
        == report["denominators"]["evidence_cases"]
        >= 800,
    )
    tests = receipt["tests"]
    record(
        "测试通过且零跳过",
        tests["tests"] > 0
        and all(tests[k] == 0 for k in ("errors", "failures", "skipped")),
    )
    record(
        "时延口径",
        all(
            report["latency_supplement_ms"][k]["n"]
            == report["denominators"]["quote_cases"]
            for k in ("baseline", "multi_agent")
        ),
    )
    meta = load(ROOT / "data/generated/meta.json")
    record(
        "数据来源与版本",
        meta["source"] == "虚构示范数据"
        and receipt["seed"] == meta["seed"]
        and receipt["data_version"] == meta["data_version"],
    )
    for entity in (
        "work_orders",
        "purchase_orders",
        "inventory_holds",
        "production_plans",
        "picking_routes",
        "replenishments",
        "cycle_counts",
        "devices",
        "drafts",
    ):
        rows = load(ROOT / "data/generated" / (entity + ".json"))
        record(
            "业务实体-" + entity,
            len(rows) == meta["counts"][entity] == len({r["job_id"] for r in rows}),
        )
    mcp = load(EVAL / "mcp.json")
    record(
        "六类只读工具真实协议",
        len(mcp["tools"]) == 6 and mcp["valid_lookup"] and mcp["invalid_id_rejected"],
    )
    for f in (
        "01-架构说明.md",
        "02-数字口径与证据台账.md",
        "03-场景与数据说明.md",
        "04-部署与离线运行.md",
        "05-提示词版本与运行记录.md",
        "schema_postgres.sql",
    ):
        record("交付文档-" + f, (ROOT / "docs" / f).is_file())
    record(
        "部署与双端入口",
        all(
            (ROOT / p).is_file()
            for p in (
                "compose.yaml",
                "Dockerfile",
                "agent_service/Dockerfile",
                "examples/review_demo.py",
                "replay.py",
            )
        ),
    )
    record(
        "冻结首版留档", (ROOT / "archive/2026-12-03-v1/data/eval/report.json").is_file()
    )
    record("声明边界", "虚构" in (ROOT / "交付说明.txt").read_text(encoding="utf-8"))
    findings = load(EVAL / "legacy_defects.json")
    record(
        "冻结异常回放",
        findings["original_reason_hit"] == 238
        and findings["replayed"]["multi_agent"]["reason_hit"] == 240,
    )
    record(
        "演示覆盖",
        all(
            term in (EVAL / "demo.txt").read_text(encoding="utf-8")
            for term in ("需求上调", "设备争用", "方案复核", "待确认", "已核价")
        ),
    )
    return result


if __name__ == "__main__":
    rounds = [check() for _ in range(3)]
    same = rounds[0] == rounds[1] == rounds[2]
    ok = same and all(rounds[0].values())
    out = {
        "consistent": same,
        "passed": ok,
        "rounds": rounds,
        "scope": "离线发布证据；外部部署范围见运行说明",
    }
    (EVAL / "selfcheck.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        "三轮",
        len(rounds[0]),
        "项",
        "通过" if ok else [k for k, v in rounds[0].items() if not v],
    )
    raise SystemExit(0 if ok else 1)
