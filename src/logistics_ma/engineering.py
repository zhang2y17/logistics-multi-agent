"""Optional infrastructure adapters. Critical decision records stay in the operational database."""

import hashlib
import json
import logging
import os
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from pydantic import BaseModel, Field
from . import config


class StructuredError(BaseModel):
    error_code: str
    retryable: bool
    context: dict = Field(default_factory=dict)


def redact_pii(text):
    text = re.sub(
        r"(?:联系人|收件人|地址|电话|手机)\s*[：:]?[^，,。;；\n]+", "[已脱敏]", text
    )
    return re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[已脱敏]", text)


class CircuitBreaker:
    def __init__(self, threshold=3, cooldown=30, clock=time.monotonic):
        self.threshold = threshold
        self.cooldown = cooldown
        self.clock = clock
        self.state = {}
        self.lock = threading.Lock()

    def call(self, key, fn):
        with self.lock:
            count, until = self.state.get(key, (0, 0))
            if until > self.clock():
                raise ConnectionError("模型熔断窗口尚未结束")
            if until:
                self.state.pop(key, None)
        try:
            result = fn()
        except Exception:
            with self.lock:
                count = self.state.get(key, (0, 0))[0] + 1
                self.state[key] = (
                    count,
                    self.clock() + self.cooldown if count >= self.threshold else 0,
                )
            raise
        with self.lock:
            self.state.pop(key, None)
        return result


class ShortCache:
    """Disposable Redis cache with process-local TTL fallback."""

    def __init__(self, url=None):
        self.local = {}
        self.lock = threading.Lock()
        self.redis = None
        if url:
            try:
                from redis import Redis

                self.redis = Redis.from_url(
                    url,
                    decode_responses=True,
                    socket_timeout=1,
                    socket_connect_timeout=1,
                )
            except ImportError:
                logging.getLogger(__name__).warning("Redis 客户端缺失，使用进程缓存")

    def get(self, key):
        if self.redis:
            try:
                v = self.redis.get(key)
                if v is not None:
                    return json.loads(v)
            except (OSError, ValueError, ConnectionError):
                pass
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Redis 查询回退 %s", type(exc).__name__
                )
        with self.lock:
            value = self.local.get(key)
            if value and value[0] > time.monotonic():
                return json.loads(value[1])
            self.local.pop(key, None)
        return None

    def put(self, key, value, ttl=60):
        data = json.dumps(value, ensure_ascii=False, sort_keys=True)
        with self.lock:
            now = time.monotonic()
            self.local = {k: v for k, v in self.local.items() if v[0] > now}
            self.local[key] = (now + ttl, data)
        if self.redis:
            try:
                self.redis.setex(key, ttl, data)
            except Exception as exc:
                logging.getLogger(__name__).warning(
                    "Redis 写缓存回退 %s", type(exc).__name__
                )


@contextmanager
def checkpoint_backend(dsn=None):
    if dsn:
        from langgraph.checkpoint.postgres import PostgresSaver

        with PostgresSaver.from_conn_string(dsn) as saver:
            saver.setup()
            yield saver
    else:
        from langgraph.checkpoint.memory import InMemorySaver

        yield InMemorySaver()


_log_lock = threading.Lock()


def observe(event, folder=None):
    """Only decision metadata is accepted; no raw requests, contact data or credentials."""
    record = {
        k: event[k]
        for k in ("operation", "decision", "block_reason", "elapsed_ms", "mode")
        if k in event
    }
    if os.getenv("LANGFUSE_ENABLED") == "1":
        try:
            from langfuse import get_client

            with get_client().start_as_current_observation(
                name="logistics.decision", as_type="span"
            ) as span:
                span.update(output=record)
        except Exception as exc:
            record["trace_fallback"] = type(exc).__name__
    target = Path(folder or config.DATA_DIR / "logs")
    target.mkdir(exist_ok=True, parents=True)
    with _log_lock, (target / "events.jsonl").open(
        "a", encoding="utf-8", newline="\n"
    ) as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def stable_digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()
