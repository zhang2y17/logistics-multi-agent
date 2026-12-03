"""Export the verified project and independently replay the extracted archive."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parent
EVAL=ROOT/"data/eval"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def files():
    entries=set()
    for mask in ("src/**/*.py","tests/*.py","examples/*.py","prompts/**/*.txt","docs/*.md","docs/*.sql",
                 "agent_service/Dockerfile","Dockerfile","compose.yaml",".dockerignore",".gitignore","pytest.ini",
                 "requirements*.txt","README.md","replay.py","自查.py","验收门禁.py","生成交付包.py","交付说明.txt",
                 "业务演示输出.txt",".wheels/*.whl","data/generated/*.json","data/eval/*.jsonl",
                 "archive/2026-12-03-v1/data/generated/*.json","archive/2026-12-03-v1/data/eval/*.jsonl",
                 "archive/2026-12-03-v1/data/eval/report.json","archive/2026-12-03-v1/src/logistics_ma/eval/*.py",
                 "archive/2026-12-03-v1/prompts/**/*.txt","archive/2026-12-03-v2/**/*"):
        entries.update(p for p in ROOT.glob(mask) if p.is_file())
    for name in ("raw_report.json","report.json","latency.json","runtime.json","mcp.json","legacy_defects.json",
                 "demo.txt","replay.json","stage_progress.json","gate.json","gate_rounds.json","selfcheck.json"):
        entries.add(EVAL/name)
    return sorted(entries)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    gate=load(EVAL/"gate.json")
    if not gate["allowed_to_declare_done"] or not load(EVAL/"selfcheck.json")["passed"]:
        raise ValueError("请先通过完整自查与原版门禁")
    name="物流协同多智能体项目-完整交付-"+datetime.now().strftime("%Y%m%d")
    dest=ROOT/(name+".zip")
    if dest.exists():
        dest=ROOT/(name+"-"+datetime.now().strftime("%H%M%S%f")+".zip")
    scratch=ROOT/".release-tmp"
    scratch.mkdir(exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            folder=Path(tmp)
            zip_path=folder/"delivery.zip"
            with zipfile.ZipFile(zip_path,"x",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
                for p in files():
                    z.write(p,name+"/"+p.relative_to(ROOT).as_posix())
            with zipfile.ZipFile(zip_path) as z:
                if z.testzip():raise ValueError("ZIP CRC 校验失败")
                z.extractall(folder)
                count=len(z.namelist())
            clone=folder/name
            env={**os.environ,"PYTHONPATH":str(clone/"src"),"PYTHONUTF8":"1","PYTHONIOENCODING":"utf-8",
                 "TMP":tmp,"TEMP":tmp,"PYTHONDONTWRITEBYTECODE":"1"}
            checks=[]
            for script in ("自查.py","验收门禁.py","replay.py","自查.py","验收门禁.py"):
                r=subprocess.run([sys.executable,script],cwd=clone,env=env,encoding="utf-8",capture_output=True)
                if r.returncode:
                    raise RuntimeError(script+"\n"+r.stdout[-3500:]+r.stderr[-3500:])
                checks.append(script)
            after=load(clone/"data/eval/raw_report.json")
            before=load(EVAL/"raw_report.json")
            for metric in ("quote_amount","exception_block","evidence_chain"):
                left=before["metrics"][metric].copy()
                right=after["metrics"][metric].copy()
                left.pop("latency_ms",None)
                right.pop("latency_ms",None)
                if left!=right:
                    raise ValueError("解压复验成绩不同 "+metric)
            verification={"archive":dest.name,"sha256":sha(zip_path),"bytes":zip_path.stat().st_size,"files":count,
                          "checks":checks,"gate":load(clone/"data/eval/gate.json"),
                          "tests":load(clone/"data/eval/replay.json")["tests"],"metrics_reproduced":True,
                          "verified_at":datetime.now().astimezone().isoformat()}
            zip_path.rename(dest)
            (EVAL/"package_verification.json").write_text(json.dumps(verification,ensure_ascii=False,indent=2)+"\n",
                                                          encoding="utf-8",newline="\n")
            print(dest,verification["sha256"],verification["tests"])
    finally:
        if scratch.is_dir() and not any(scratch.iterdir()):
            scratch.rmdir()


if __name__=="__main__":
    main()
