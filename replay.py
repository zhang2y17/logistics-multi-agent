"""Rebuild, test and publish one complete offline run without extending the frozen scorer."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
EVAL = ROOT / "data/eval"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main():
    runs = EVAL / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="replay-", dir=runs) as directory:
        work = Path(directory)
        original = Path("archive/2026-12-03-v1/data")
        for folder in ("src", "tests", "examples", "prompts", original):
            shutil.copytree(
                ROOT / folder,
                work / folder,
                ignore=shutil.ignore_patterns("__pycache__", "*.db"),
            )
        env = {
            **os.environ,
            "PYTHONPATH": str(work / "src"),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "TMP": directory,
            "TEMP": directory,
            "AI_BASE_URL": "",
            "AI_MODEL": "",
            "DATABASE_URL": "",
            "MCP_URL": "",
            "CHECKPOINT_DSN": "",
            "CELERY_BROKER_URL": "",
            "REDIS_URL": "",
            "LANGFUSE_ENABLED": "0",
            "LANGCHAIN_TRACING_V2": "false",
            "LANGSMITH_TRACING": "false",
        }

        def run(args, python=sys.executable):
            cmd = [python, *args]
            done = subprocess.run(
                cmd, cwd=work, env=env, encoding="utf-8", capture_output=True
            )
            if done.returncode:
                raise RuntimeError(
                    " ".join(map(str, args))
                    + "\n"
                    + done.stdout[-5000:]
                    + done.stderr[-3000:]
                )
            return done.stdout

        run(["-m", "logistics_ma.eval.build_data"])
        manifest = {}
        for pattern in ("data/generated/*.json", "data/eval/*.jsonl"):
            packaged = {p.name for p in ROOT.glob(pattern)}
            rebuilt = {p.name for p in work.glob(pattern)}
            if packaged != rebuilt:
                raise ValueError("数据文件清单有差异")
            for p in work.glob(pattern):
                name = p.relative_to(work).as_posix()
                manifest[name] = digest(p)
                if manifest[name] != digest(ROOT / name):
                    raise ValueError("重建数据差异 " + name)
        run(["-m", "logistics_ma.eval.run_eval"])
        latency = json.loads(run(["-m", "logistics_ma.eval.latency"]))
        demo = run(["examples/review_demo.py"])
        run(
            [
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "tests",
                "--junitxml",
                "test-result.xml",
            ]
        )
        suites = ElementTree.parse(work / "test-result.xml").findall("testsuite")
        tests = {
            k: sum(int(s.attrib[k]) for s in suites)
            for k in ("tests", "skipped", "errors", "failures")
        }
        if not tests["tests"] or any(
            tests[k] for k in ("skipped", "errors", "failures")
        ):
            raise ValueError(tests)
        raw = work / "data/eval/report.json"
        scored = json.loads(raw.read_text(encoding="utf-8"))
        now = datetime.now().astimezone()
        versions = {
            "requirement": "requirement/v1",
            "proposal": "proposal/v1",
            "review": "review/v1",
        }
        provenance = {
            "generated_at": now.isoformat(),
            "python": sys.version.split()[0],
            "packages": {
                k: version(k)
                for k in (
                    "langgraph",
                    "pydantic",
                    "pytest",
                    "pyoxigraph",
                    "langchain-core",
                )
            },
            "test_cases": [
                t.attrib["classname"] + "::" + t.attrib["name"]
                for s in suites
                for t in s.findall("testcase")
            ],
            "execution_mode": "rules",
            "seed": scored["seed"],
            "data_version": "2026.12-v2",
            "tests": tests,
            "prompt_version": versions,
            "frozen_inputs_sha256": manifest,
            "evaluator_sha256": digest(work / "src/logistics_ma/eval/run_eval.py"),
            "source_sha256": {
                p.relative_to(work).as_posix(): digest(p)
                for folder in ("src", "prompts", "tests", "examples")
                for p in (work / folder).rglob("*")
                if p.is_file() and p.suffix in (".py", ".txt")
            },
        }
        result = work / "verified"
        result.mkdir()
        if os.getenv("MCP_PYTHON"):
            receipt = json.loads(
                run(["examples/check_mcp.py"], os.environ["MCP_PYTHON"])
                .strip()
                .splitlines()[-1]
            )
            save(result / "mcp.json", receipt)
        (result / "demo.txt").write_text(demo, encoding="utf-8", newline="\n")
        if (work / "examples/verify_legacy.py").exists():
            save(
                result / "legacy_defects.json",
                json.loads(run(["examples/verify_legacy.py"])),
            )
        shutil.copyfile(raw, result / "raw_report.json")
        scored.update(
            latency_supplement_ms=latency,
            tests=tests,
            prompt_version=versions,
            data_version="2026.12-v2",
        )
        save(result / "report.json", scored)
        save(result / "latency.json", latency)
        save(result / "replay.json", provenance)
        dest = runs / now.strftime("%Y%m%d-%H%M%S-%f")
        result.rename(dest)
        for p in dest.iterdir():
            target = EVAL / p.name
            temp = work / p.name
            shutil.copyfile(p, temp)
            temp.replace(target)
        print("离线重放", dest.name, tests, scored["denominators"])


if __name__ == "__main__":
    main()
