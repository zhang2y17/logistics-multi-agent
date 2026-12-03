"""Structured chat completion boundary. System instructions and evidence use separate messages."""

import json
import os
from contextvars import ContextVar
from http.client import HTTPException
from .engineering import CircuitBreaker
from urllib.request import Request, urlopen
from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from . import config


circuit_breaker = CircuitBreaker()
used_backup = ContextVar("used_backup", default=False)


def structured(version, data, schema, *, transport=None, model=None):
    primary = model or config.AI_MODEL
    used_backup.set(False)

    def call(name):
        return circuit_breaker.call(
            (config.AI_BASE_URL, name),
            lambda: _complete(version, data, schema, transport, name),
        )

    try:
        return call(primary)
    except (ValueError, OSError, HTTPException, KeyError, IndexError, TypeError):
        backup_model = os.getenv("AI_BACKUP_MODEL", "").strip()
        if not backup_model or backup_model == primary:
            raise
        result = call(backup_model)
        used_backup.set(True)
        return result


def _complete(version, data, schema, transport, model):
    system = (config.PROJECT_ROOT / "prompts" / f"{version}.txt").read_text(
        encoding="utf-8"
    )
    prompt = ChatPromptTemplate.from_messages(
        [SystemMessage(content=system), ("human", "{facts}")]
    )
    msgs = prompt.invoke({"facts": json.dumps(data, ensure_ascii=False)}).to_messages()
    body = {
        "model": model or config.AI_MODEL,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system" if m.type == "system" else "user", "content": m.content}
            for m in msgs
        ],
    }
    headers = {"Content-Type": "application/json"}
    if config.AI_API_KEY:
        headers["Authorization"] = "Bearer " + config.AI_API_KEY
    request = Request(
        config.AI_BASE_URL.rstrip("/") + "/chat/completions",
        json.dumps(body).encode(),
        headers,
    )
    with (transport or urlopen)(request, timeout=config.AI_TIMEOUT) as response:
        completion = json.load(response)
    return schema.model_validate_json(completion["choices"][0]["message"]["content"])
