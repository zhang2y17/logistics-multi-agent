"""The only business write is an explicit operator approval. Forecasts never reserve stock."""

import json
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from .engineering import stable_digest


class Approval(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=96)
    approver: str = Field(min_length=1, max_length=96)


class ApprovalConflict(ValueError):
    pass


def approve(store, approval: Approval, request, outcome):
    if outcome["decision"] != "issue":
        raise ApprovalConflict("拦截中的建议无法审批")
    digest = stable_digest(
        {
            "request": request,
            "approver": approval.approver,
            "decision": outcome["decision"],
            "quote": outcome.get("quote"),
            "plan": outcome.get("plan"),
            "evidence": outcome.get("evidence", []),
        }
    )
    receipt = {
        "idempotency_key": approval.idempotency_key,
        "approver": approval.approver,
        "digest": digest,
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "evidence": outcome.get("evidence", []),
    }
    ph = "%s" if store.backend == "postgresql" else "?"
    tx = store.conn.transaction() if store.backend == "postgresql" else store.conn
    with tx:
        cur = store.conn.cursor()
        try:
            cur.execute(
                "INSERT INTO approvals(idempotency_key,digest,receipt) VALUES ("
                + ",".join([ph] * 3)
                + ") ON CONFLICT(idempotency_key) DO NOTHING",
                (
                    approval.idempotency_key,
                    digest,
                    json.dumps(receipt, ensure_ascii=False),
                ),
            )
            cur.execute(
                "SELECT digest,receipt FROM approvals WHERE idempotency_key=" + ph,
                (approval.idempotency_key,),
            )
            stored_digest, stored = cur.fetchone()
            if digest != stored_digest:
                raise ApprovalConflict("幂等键已用于其他请求或审批人")
            return json.loads(stored)
        finally:
            cur.close()
