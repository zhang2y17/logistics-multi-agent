"""强制验收门禁 —— 由需求方写死，Codex 不许修改本文件。

用法（在项目根目录、PYTHONPATH=src 下）：
    python 验收门禁.py

判定规则：
- 逐条检查提示词第 4/5/6 节的全部要求，只看真实文件和源码，不看说明文档里的自述。
- 任何一项 FAIL，allowed_to_declare_done = false，不许回报"完成"。
- 本文件自身 SHA256 被需求方记录。若被改动，自检直接失败。
- 结果写入 data/eval/gate.json，退出码 0=全部通过，1=存在未通过项。

本脚本只依赖 Python 标准库，不 import 任何第三方包，避免换环境跑不起来。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
DATA = ROOT / "data"
CHECKS: list[tuple[str, str, bool, str]] = []


def check(group: str, name: str, ok: bool, evidence: str = "") -> None:
    CHECKS.append((group, name, bool(ok), evidence))


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def all_source() -> str:
    if not SRC.exists():
        return ""
    return "\n".join(read(p) for p in SRC.rglob("*.py"))


def source_files() -> list[Path]:
    return list(SRC.rglob("*.py")) if SRC.exists() else []


def agent_exists(name: str) -> bool:
    """Agent 必须真的被构造：build_<name>_agent 或 <Name>Agent 类。"""
    src = all_source()
    pattern = rf"def\s+build_{re.escape(name)}_agent\b|class\s+{re.escape(name.title())}Agent\b"
    return re.search(pattern, src, re.IGNORECASE) is not None


def has_subgraph(name: str) -> bool:
    """Agent 必须独立子图：其定义附近出现 StateGraph。"""
    for p in source_files():
        text = read(p)
        m = re.search(rf"def\s+build_{re.escape(name)}_agent\b", text)
        if m:
            tail = text[m.start():m.start() + 2000]
            if "StateGraph" in tail:
                return True
    return False


def json_load(path: Path) -> dict:
    try:
        return json.loads(read(path))
    except (ValueError, OSError):
        return {}


# ---------------------------------------------------------------- 0. 自检
EXPECTED_SELF_SHA = "644084e14584250a4eff63f3a7b65d41a26183bb1219f2820507bd328b9e4f84"


def normalized_self_sha() -> str:
    """把哈希行本身规范化后再算，避免‘填入哈希改变哈希’的循环。"""
    raw = ROOT.joinpath("验收门禁.py").read_bytes().decode("utf-8")
    normalized = re.sub(
        r'EXPECTED_SELF_SHA\s*=\s*"[0-9a-f]*"',
        'EXPECTED_SELF_SHA = "__SHA__"',
        raw,
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


self_sha = normalized_self_sha()
if EXPECTED_SELF_SHA:
    check("0.门禁完整性", "验收门禁.py 未被修改", self_sha == EXPECTED_SELF_SHA,
          f"实际 {self_sha}")

# ------------------------------------------- 4.1 方向4 供应链协同 Agent
SUPPLY_AGENTS = ["purchase", "inventory", "production_plan", "logistics"]
for a in SUPPLY_AGENTS:
    check("4.1供应链协同", f"Agent {a} 存在", agent_exists(a))
    check("4.1供应链协同", f"Agent {a} 独立子图", has_subgraph(a))
check("4.1供应链协同", "需求预测变化触发补货推演链路",
      bool(re.search(r"replenish|补货", all_source(), re.IGNORECASE)))
check("4.1供应链协同", "产能与运力联动的统一输出",
      "production_plan" in all_source() and "capacity" in all_source())

# ------------------------------------------- 4.2 方向5 仓储运营 Agent
WAREHOUSE_AGENTS = ["inbound", "picking", "replenishment", "cycle_count", "warehouse_dispatch"]
for a in WAREHOUSE_AGENTS:
    check("4.2仓储运营", f"Agent {a} 存在", agent_exists(a))
    check("4.2仓储运营", f"Agent {a} 独立子图", has_subgraph(a))
check("4.2仓储运营", "AGV/设备调度接口层有代码落点",
      bool(re.search(r"\bAGV\b|device_dispatch|设备调度", all_source())))

# ------------------------------------------- 4.3 方向6 报价与方案 Agent
QUOTE_AGENTS = ["requirement", "resource_query", "pricing", "proposal", "review"]
for a in QUOTE_AGENTS:
    check("4.3报价方案", f"Agent {a} 存在", agent_exists(a))
    check("4.3报价方案", f"Agent {a} 独立子图", has_subgraph(a))
check("4.3报价方案", "方案金额只引用计算结果不自行生成",
      "proposal" in all_source() and "from_cents" in all_source())

# ------------------------------------------- 4.4 跨 Agent 硬约束
cross = read(ROOT / "tests" / "test_cross_agent.py")
check("4.4跨Agent约束", "跨Agent拦截测试文件存在", bool(cross))
if cross:
    n_tests = len(re.findall(r"def\s+test_", cross))
    check("4.4跨Agent约束", f"跨Agent测试用例 >= 3（实际 {n_tests}）", n_tests >= 3)
check("4.4跨Agent约束", "报价承诺前校验运力与仓储",
      bool(re.search(r"capacity|运力", all_source())) and bool(re.search(r"stock|库存", all_source())))
check("4.4跨Agent约束", "冲突仲裁有独立结论",
      "conflict" in all_source() or "仲裁" in all_source())

# ------------------------------------------- 5. 技术栈
src = all_source()
check("5.技术栈", "LangGraph StateGraph 编排", "StateGraph" in src)
check("5.技术栈", "LangChain 真实使用（提示词模板/链）",
      bool(re.search(r"ChatPromptTemplate|PromptTemplate|Runnable", src)))
check("5.技术栈", "FastMCP 工具层文件存在",
      any("mcp" in p.name.lower() or "tools" in p.name.lower() for p in source_files()))
check("5.技术栈", "FastMCP 真被调用", bool(re.search(r"from fastmcp|import fastmcp|FastMCP", src)))
check("5.技术栈", "模型客户端 OpenAI 兼容端点", "chat/completions" in src)
check("5.技术栈", "模型节点 >= 3",
      len(re.findall(r"chat/completions|model_outline|model_extract|model_review", src)) >= 3
      or len(re.findall(r"def\s+model_\w+", src)) >= 3)
check("5.技术栈", "Pydantic 约束边界", "BaseModel" in src and "Field" in src)
check("5.技术栈", "PyOxigraph SPARQL", "pyoxigraph" in src and "SPARQL" in src or "SELECT" in src)
check("5.技术栈", "PostgreSQL DDL 存在",
      (ROOT / "docs" / "schema_postgres.sql").exists() or (ROOT / "schema_postgres.sql").exists())
check("5.技术栈", "pytest 测试目录", (ROOT / "tests").is_dir())
check("5.技术栈", "Docker Compose 存在", (ROOT / "compose.yaml").exists() or (ROOT / "docker-compose.yml").exists())
check("5.技术栈", "Dockerfile 存在", any(p.name == "Dockerfile" for p in ROOT.rglob("Dockerfile")))

# ------------------------------------------- 6.4 安全与工程化 11 项
SECURITY = {
    "AI只出建议不落库": [r"approval|审批|approver"],
    "MCP工具只读": [r"read_only|只读"],
    "PromptInjection隔离": [r"injection|注入|untrusted"],
    "PII脱敏": [r"redact|脱敏|mask_pii|pii"],
    "幂等键": [r"idempot|幂等|idempotency_key"],
    "熔断": [r"circuit_breaker|熔断"],
    "StructuredError": [r"StructuredError|error_code|retryable"],
    "P95延迟统计": [r"p95|P95"],
    "Langfuse接口与降级": [r"langfuse"],
    "PostgresSaver/checkpoint": [r"PostgresSaver|checkpoint|MemorySaver"],
    "Redis接口与降级": [r"redis"],
    "Celery任务接口": [r"celery"],
    "备用模型降级": [r"fallback_model|备用模型|backup_model"],
}
for name, pats in SECURITY.items():
    hit = any(re.search(p, src, re.IGNORECASE) for p in pats)
    check("6.4安全工程化", name, hit)

# ------------------------------------------- 6.5 数据与评测规模
meta = json_load(DATA / "generated" / "meta.json")
counts = meta.get("counts", {})
report = json_load(DATA / "eval" / "report.json")
denom = report.get("denominators", {})
scale_targets = {
    "cities": 22, "lanes": 400, "rate_cards": 1200, "carriers": 60,
    "warehouses": 5, "skus": 300,
}
for key, target in scale_targets.items():
    actual = counts.get(key, 0)
    check("6.5数据规模", f"{key} >= {target}（实际 {actual}）", actual >= target)
eval_targets = {
    "quote_cases": 800, "exception_cases": 500,
    "evidence_cases": 800, "exception_controls": 80,
}
for key, target in eval_targets.items():
    actual = denom.get(key, 0)
    check("6.5评测规模", f"{key} >= {target}（实际 {actual}）", actual >= target)
by_kind = report.get("metrics", {}).get("exception_block", {}).get("by_kind", {})
check("6.5评测规模", f"异常类型 >= 15（实际 {len(by_kind)}）", len(by_kind) >= 15)
check("6.5评测规模", "meta.json 记录版本/种子升级",
      bool(meta.get("seed")) and bool(meta.get("version") or meta.get("data_version")))

# 不复用被测代码做真值：reference.py 存在且与 pricing.py 不同
ref = read(SRC / "logistics_ma" / "reference.py")
price = read(SRC / "logistics_ma" / "pricing.py")
check("6.5真值独立", "独立参考实现存在且与计价内核不同",
      "Fraction" in ref and ref != price and bool(ref))

# ------------------------------------------- 6.6 测试文件
TEST_FILES = ["test_pricing.py", "test_agents.py", "test_cross_agent.py",
              "test_tools.py", "test_security.py", "test_eval_contract.py"]
for f in TEST_FILES:
    check("6.6测试", f"{f} 存在", (ROOT / "tests" / f).exists())

# ------------------------------------------- 6.7/6.8 部署与文档
DOC_FILES = ["01-架构说明.md", "02-数字口径与证据台账.md", "03-场景与数据说明.md",
             "04-部署与离线运行.md", "05-提示词版本与运行记录.md", "schema_postgres.sql"]
for f in DOC_FILES:
    check("6.8文档", f"docs/{f} 存在", (ROOT / "docs" / f).exists())

# ------------------------------------------- 6.9 可观测性与运行记录
check("6.9可观测", "selfcheck.json 存在", (DATA / "eval" / "selfcheck.json").exists())
check("6.9可观测", "报告保留 sample_failures", "sample_failures" in json.dumps(report))
check("6.9可观测", "提示词目录带版本号",
      any((ROOT / "prompts").rglob("*.txt")) and bool(re.search(r"v\d+|version", str(list((ROOT / "prompts").rglob("*"))))))
check("6.9可观测", "运行记录记录提示词版本",
      bool(re.search(r"prompt_version|demo_prompt", json.dumps(report) + json_load(DATA / "eval" / "replay.json").__str__())))

# ------------------------------------------- 6.10 待查缺陷
exc = report.get("metrics", {}).get("exception_block", {}).get("multi_agent", {})
rh = exc.get("reason_hit", 0)
tot = exc.get("total", 0)
check("6.10缺陷", f"异常原因命中 {rh}/{tot} 已修复到 100%", tot > 0 and rh == tot,
      f"实际 {rh}/{tot}")

# ------------------------------------------- 6.11 演示可复现
check("6.11演示", "最小演示入口存在",
      (ROOT / "examples" / "review_demo.py").exists() or (ROOT / "demo.py").exists())
check("6.11演示", "重放入口存在", (ROOT / "replay.py").exists())
readme = read(ROOT / "README.md")
steps = ["build_data", "run_eval", "review_demo", "pytest"]
check("6.11演示", "README 给出四步命令",
      all(s in readme for s in steps),
      "缺：" + ",".join(s for s in steps if s not in readme))

# ------------------------------------------- 6.12 仓库卫生
check("6.12卫生", "archive/ 版本快照目录存在", (ROOT / "archive").is_dir())
check("6.12卫生", ".gitignore 存在", (ROOT / ".gitignore").exists())

# ------------------------------------------- 7. 数字口径（不许手工改报告）
check("7.数字口径", "报告generated_at存在", bool(report.get("generated_at")))
check("7.数字口径", "报告execution_mode记录", bool(report.get("execution_mode")))
qa = report.get("metrics", {}).get("quote_amount", {})
check("7.数字口径", "报价基线是真实对照非稻草人",
      qa.get("baseline", {}).get("correct", 999) < qa.get("baseline", {}).get("total", 0),
      f"基线 {qa.get('baseline')}")

# ================================================================ 汇总
passed = sum(1 for _, _, ok, _ in CHECKS if ok)
total = len(CHECKS)
allowed = passed == total
summary = {
    "self_sha256": self_sha,
    "passed": passed,
    "total": total,
    "allowed_to_declare_done": allowed,
    "failed": [
        {"group": g, "item": n, "evidence": e}
        for g, n, ok, e in CHECKS if not ok
    ],
}

out = DATA / "eval" / "gate.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

print(f"验收门禁：{passed}/{total} 通过")
if allowed:
    print("ALLOWED_TO_DECLARE_DONE=TRUE")
else:
    print("ALLOWED_TO_DECLARE_DONE=FALSE")
    print("未通过项（必须全部修完才能回报完成）：")
    for g, n, ok, e in CHECKS:
        if not ok:
            print(f"  [{g}] {n}" + (f"  -> {e}" if e else ""))
    print(f"完整清单见 {out}")

sys.exit(0 if allowed else 1)
