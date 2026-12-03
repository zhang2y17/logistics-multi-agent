"""Celery worker entry. Batch proposals use the same coordinator as synchronous execution."""

import os
from .service import application, advise


def batch_proposals(requests):
    if not isinstance(requests, list) or not 1 <= len(requests) <= 100:
        raise ValueError("批次须包含 1 至 100 个请求")
    with application() as (graph, store):
        return [advise(graph, req) for req in requests]


def create_worker():
    from celery import Celery

    app = Celery(
        "logistics",
        broker=os.environ["CELERY_BROKER_URL"],
        backend=os.environ.get("CELERY_RESULT_BACKEND"),
    )
    app.task(name="logistics.batch_proposals")(batch_proposals)
    return app


if os.getenv("CELERY_BROKER_URL"):
    app = create_worker()
