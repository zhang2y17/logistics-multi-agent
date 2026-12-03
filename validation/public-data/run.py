"""Replay public freight facts through the local advice HTTP service.
Run from the project root with its Python interpreter:
    python validation/public-data/run.py
"""
import hashlib
import json
import os
import sys
import tempfile
import threading
from concurrent.futures import Future
from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal
from http.server import HTTPServer
from importlib.metadata import version
from math import prod
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.dont_write_bytecode = True
for env_name in ("MCP_URL", "AI_BASE_URL", "AI_MODEL", "DATABASE_URL", "CHECKPOINT_DSN", "REDIS_URL"):
    os.environ[env_name] = ""
os.environ.update(LANGFUSE_ENABLED="0", LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false")

from logistics_ma import config
from logistics_ma.demo import demo_request
from logistics_ma.graph_kg import KnowledgeGraph
from logistics_ma.reference import reference_total_cents
from logistics_ma.service import handler, runtime
from logistics_ma.store import SqliteStore

PRODUCTS = [
    dict(name="BILLY", article="002.638.50", sku="SKU9901", cm=[206, 30, 13], kg="36.85",
         url="https://www.ikea.com/nl/en/p/billy-bookcase-white-00263850/"),
    dict(name="LACK", article="304.499.08", sku="SKU9902", cm=[75, 55, 5], kg="3.59",
         url="https://www.ikea.com/ie/en/p/lack-side-table-white-30449908/"),
]
FREIGHT = [
    dict(origin="商洛", destination="西安", cargo="蔬菜", day="2022-01-04", weight="7500公斤", kg=7500,
         url="https://news.youth.cn/hotnews_41880/202201/t20220117_13393241.htm"),
    dict(origin="汉中", destination="西安", cargo="蔬菜和生活物资", day="2022-01-05", weight="25吨", kg=25000,
         url="https://acftu.people.com.cn/n1/2022/0110/c67502-32327652.html"),
]
STOCK = 10


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def volume(product):
    return Decimal(prod(product["cm"])) / 1_000_000


def stage_snapshot(tmp):
    for source in config.GENERATED_DIR.glob("*.json"):
        (tmp / source.name).write_bytes(source.read_bytes())
    skus = load(tmp / "skus.json")
    stock = load(tmp / "inventory.json")
    bin_id = next(r["bin_id"] for r in stock if r["warehouse_id"] == "WH-BJ" and r["sku_id"] == "SKU0024")
    for product in PRODUCTS:
        assert all(r["sku_id"] != product["sku"] for r in skus)
        skus.append(dict(sku_id=product["sku"], name=product["name"], category="家具",
                         unit_weight_kg=float(product["kg"]), unit_volume_m3=float(volume(product))))
        stock.append(dict(warehouse_id="WH-BJ", sku_id=product["sku"], bin_id=bin_id, qty=STOCK))
    save(tmp / "skus.json", skus)
    save(tmp / "inventory.json", stock)


@contextmanager
def endpoint(tmp):
    ready = Future()
    def serve():
        try:
            with closing(SqliteStore(":memory:").load(tmp)) as db:
                graph = runtime(KnowledgeGraph.from_files(tmp), db)
                with HTTPServer(("127.0.0.1", 0), handler(graph, db)) as server:
                    ready.set_result(server)
                    server.serve_forever()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            else:
                raise
    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    server = ready.result(timeout=30)
    try:
        yield "http://127.0.0.1:" + str(server.server_port) + "/advice"
    finally:
        server.shutdown()
        worker.join(timeout=10)


def request_case(endpoint_url, label, req, expected):
    packet = json.dumps({"request": req}, ensure_ascii=False).encode()
    client = build_opener(ProxyHandler({}))
    with client.open(Request(endpoint_url, packet, {"Content-Type": "application/json"}), timeout=30) as resp:
        result = json.load(resp)
        status = resp.status
    quote = result.get("quote") or {}
    return dict(case=label, input=req, http_status=status, decision=result["decision"], reason=result["block_reason"],
                expected_decision=expected, cents=quote.get("total_cents"), contract=quote.get("contract_id"),
                contract_version=quote.get("contract_version"), breakdown=quote.get("breakdown"),
                proposal=result.get("proposal"), intake=result.get("intake_result"), review=result.get("review_result"),
                evidence=result.get("evidence"), warnings=result.get("warnings"))


def run_tests(url, cards):
    rows = []
    for fact in FREIGHT:
        tonnes = Decimal(fact["kg"]) / 1000
        for unit in [fact["weight"], f"{tonnes}吨" if "公斤" in fact["weight"] else f"{fact['kg']}公斤"]:
            # ISO date here identifies the reported dispatch. It supplies no historical contract.
            text = f"{fact['origin']}到{fact['destination']}，{fact['cargo']}，{unit}，发运日期 {fact['day']}"
            row = request_case(url, fact["origin"] + "-" + unit, {"text": text}, "block")
            parsed = row["intake"]["parsed"]
            row["checks"] = dict(no_promise=row["decision"] == "block" and row["cents"] is None
                                and row["proposal"]["status"] == "待确认",
                                route=parsed.get("origin") == fact["origin"] and parsed.get("destination") == fact["destination"],
                                weight=parsed.get("weight_kg") == fact["kg"])
            rows.append(row)
    for p in PRODUCTS:
        for variant, qty, reason in [("normal", STOCK, "NONE"), ("stock", STOCK + 1, "STOCK_SHORT"),
                                     ("volume_mismatch", STOCK, "TASK_CONFLICT")]:
            req = demo_request("ready")
            req["task"].update(sku_id=p["sku"], qty=qty)
            kg = Decimal(p["kg"]) * qty
            m3 = volume(p) * qty + (Decimal("0.001") if variant == "volume_mismatch" else 0)
            req["inquiry"].update(pieces=qty, weight_kg=float(kg), volume_m3=float(m3))
            req["request_id"] = p["name"] + "-" + variant
            expected = "issue" if variant == "normal" else "block"
            row = request_case(url, req["request_id"], req, expected)
            checks = dict(decision=row["decision"] == expected, reason=row["reason"] == reason)
            if expected == "issue":
                billable = max(kg, m3 * 250)
                card = cards.get((row["contract"], row["contract_version"]))
                reference = reference_total_cents(card, kg, m3, False, True) if card else None
                row.update(expected_cents=reference, expected_billable_kg=str(billable))
                checks.update(chargeable_weight=Decimal(str((row["breakdown"] or {}).get("chargeable_kg", -1))) == billable,
                              price=reference is not None and row["cents"] == reference,
                              independent_review=(row["review"] or {}).get("reason") == "NONE")
            else:
                checks["no_promise"] = row["cents"] is None and row["proposal"]["status"] == "待确认"
            row["checks"] = checks
            rows.append(row)
    # Keep every field and the simulated stock identical; vary only the mass unit.
    control = next(r for r in rows if r["case"] == "BILLY-normal")
    for weight_text in ("368.5公斤", "0.3685吨"):
        req = dict(control["input"])
        req.pop("inquiry")
        req["text"] = f"宝鸡到临汾，10件，{weight_text}，0.8034立方米，不提货，需送货，2026-12-05"
        row = request_case(url, "BILLY-text-" + weight_text, req, "issue")
        row["checks"] = dict(weight=row["intake"]["parsed"].get("weight_kg") == 368.5,
                             decision=row["decision"] == "issue",
                             same_price=row["cents"] == control["expected_cents"] and row["cents"] is not None)
        rows.append(row)
    return rows


def main():
    inputs = sorted(config.GENERATED_DIR.glob("*.json"))
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    with tempfile.TemporaryDirectory(dir=HERE) as folder:
        tmp = Path(folder)
        stage_snapshot(tmp)
        config.DATA_DIR = tmp  # service observation logs stay with the isolated test
        cards = {(r["contract_id"], r["version"]): r for r in load(tmp / "rate_cards.json")}
        with endpoint(tmp) as url:
            rows = run_tests(url, cards)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest() == hashes[p.name] for p in inputs)
    failures = {r["case"]: [k for k, ok in r["checks"].items() if not ok] for r in rows if not all(r["checks"].values())}
    report = dict(run_at=datetime.now().astimezone().isoformat(), python=sys.version.split()[0], langgraph=version("langgraph"),
                  mode="rules / localhost HTTP / SQLite in memory / PyOxigraph", public_product_specs=PRODUCTS,
                  public_shipments=FREIGHT, normalization="县区归入地级市，发运日期格式化为 ISO，两种重量表达等值。测试文本依据公开事实改写。",
                  assumptions="家具用宝鸡至临汾示范线路、2026-12-05、每款测试库存10件、示范合同和运力。尺寸单位厘米，重量为单包毛重。运费是测试输出。",
                  input_sha256=hashes, cases=rows, failed_checks=failures)
    save(HERE / "results.json", report)
    for r in rows:
        print(r["case"], r["http_status"], r["decision"], r["reason"], r["cents"], r["checks"])
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
