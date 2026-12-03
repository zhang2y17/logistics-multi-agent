"""Local JSON service. Explicit snapshot loading is separate from customer requests."""

import hmac
import json
import os
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pydantic import BaseModel, Field, ValidationError
from . import config
from .agents.quote import build_quote_agent
from .agents.supply import build_supply_agent
from .agents.supervisor import build_supervisor
from .agents.warehouse import build_warehouse_agent
from .approval import Approval, ApprovalConflict, approve
from .engineering import (
    ShortCache,
    StructuredError,
    checkpoint_backend,
    observe,
    stable_digest,
)
from .graph_kg import KnowledgeGraph
from .store import open_store


class AdviceRequest(BaseModel):
    request: dict
    workflow_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,80}$")


def runtime(graph, store, saver=None):
    return build_supervisor(
        graph,
        store,
        {
            "quote": build_quote_agent(graph),
            "supply": build_supply_agent(graph, store),
            "warehouse": build_warehouse_agent(graph, store),
        },
        checkpointer=saver,
    )


@contextmanager
def application():
    db = (
        open_store()
        if config.DATABASE_URL
        else open_store(config.GENERATED_DIR / "service.db")
    )
    try:
        with checkpoint_backend(os.getenv("CHECKPOINT_DSN")) as saver:
            yield runtime(KnowledgeGraph.from_files(), db, saver), db
    finally:
        db.close()


def advise(supervisor, request, thread=None):
    key = thread or uuid.uuid4().hex
    start = time.perf_counter()
    graph_config = {"configurable": {"thread_id": key}}
    if thread and request is not None and supervisor.get_state(graph_config).values:
        raise ApprovalConflict("工作流编号已存在")
    if request is None and not supervisor.get_state(graph_config).next:
        raise ValueError("该工作流没有可恢复的步骤")
    state = supervisor.invoke(
        {"request": request} if request is not None else None, config=graph_config
    )
    result = {
        k: state[k]
        for k in (
            "decision",
            "block_reason",
            "quote",
            "proposal",
            "plan",
            "steps",
            "evidence",
            "warnings",
            "review_result",
            "intake_result",
        )
        if k in state
    }
    observe(
        dict(
            operation=state["intent"],
            decision=result["decision"],
            block_reason=result["block_reason"],
            elapsed_ms=round(1000 * (time.perf_counter() - start), 2),
            mode=result.get("proposal", {}).get("mode", "rules"),
        )
    )
    result["workflow_id"] = key
    return result


def handler(supervisor, store):
    cache = ShortCache(os.getenv("REDIS_URL"))

    class Handler(BaseHTTPRequestHandler):
        def send_json(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def error(self, status, code, retry=False):
            self.send_json(
                status,
                StructuredError(
                    error_code=code, retryable=retry, context={"path": self.path}
                ).model_dump(),
            )

        def do_GET(self):
            if self.path == "/health":
                self.send_json(200, {"ready": True, "store": store.backend})
            else:
                self.error(404, "NOT_FOUND")

        def do_POST(self):
            if self.path not in ("/advice", "/approve", "/resume"):
                return self.error(404, "NOT_FOUND")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 65536:
                    return self.error(400, "INVALID_BODY")
                body = json.loads(self.rfile.read(length))
                data = AdviceRequest.model_validate(body)
                request = data.request
                if self.path in ("/approve", "/resume"):
                    token = os.getenv("APPROVAL_TOKEN", "")
                    if not token or not hmac.compare_digest(
                        self.headers.get("Authorization", "").encode(),
                        ("Bearer " + token).encode(),
                    ):
                        return self.error(403, "APPROVAL_REQUIRED")
                    if self.path == "/resume":
                        if not data.workflow_id:
                            return self.error(400, "MISSING_WORKFLOW")
                        return self.send_json(
                            200, advise(supervisor, None, thread=data.workflow_id)
                        )
                    key = Approval(
                        idempotency_key=self.headers.get("Idempotency-Key", ""),
                        approver=os.getenv("APPROVER_ID", ""),
                    )
                    # Cached receipts corroborate a persistent idempotency record. SQL remains authoritative.
                    tag = "approval:" + stable_digest(
                        [key.approver, key.idempotency_key]
                    )
                    previous = cache.get(tag)
                    fingerprint = stable_digest(request)
                    if previous and previous != fingerprint:
                        return self.error(409, "IDEMPOTENCY_CONFLICT")
                    result = approve(store, key, request, advise(supervisor, request))
                    cache.put(tag, fingerprint)
                else:
                    result = advise(supervisor, request, thread=data.workflow_id)
                self.send_json(200, result)
            except ApprovalConflict:
                self.error(409, "APPROVAL_CONFLICT")
            except (ValueError, ValidationError, KeyError, TypeError):
                self.error(400, "INVALID_REQUEST")
            except Exception:
                self.error(503, "DEPENDENCY_UNAVAILABLE", True)

    return Handler


def main():
    with application() as (graph, store):
        with HTTPServer(
            (os.getenv("BIND_HOST", "127.0.0.1"), int(os.getenv("PORT", "8080"))),
            handler(graph, store),
        ) as server:
            server.serve_forever()


if __name__ == "__main__":
    main()
