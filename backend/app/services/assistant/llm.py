"""OpenAI Responses API для ассистента (SDK openai 3.x).

store=False: ответы у OpenAI не хранятся; reasoning-модели получают свои
рассуждения обратно через include=["reasoning.encrypted_content"].
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.core.config import settings


class LlmError(Exception):
    pass


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_cached: int = 0
    tokens_out: int = 0

    def add(self, usage: Any) -> None:
        if usage is None:
            return
        self.tokens_in += int(getattr(usage, "input_tokens", 0) or 0)
        details = getattr(usage, "input_tokens_details", None)
        self.tokens_cached += int(getattr(details, "cached_tokens", 0) or 0)
        self.tokens_out += int(getattr(usage, "output_tokens", 0) or 0)


def _client():
    from openai import AsyncOpenAI

    if not settings.OPENAI_API_KEY:
        raise LlmError("OPENAI_API_KEY не задан")
    return AsyncOpenAI(api_key=settings.OPENAI_API_KEY, timeout=120, max_retries=2)


def reasoning_for(model: str) -> dict | None:
    """Глубина рассуждений: своя у дешёвой модели и у модели ответов. Пусто — по умолчанию модели."""
    if model == settings.AI_ASSISTANT_SMALL_MODEL and settings.AI_ASSISTANT_SMALL_REASONING:
        return {"effort": settings.AI_ASSISTANT_SMALL_REASONING}
    if model in (settings.AI_ASSISTANT_MODEL, settings.AI_ASSISTANT_FALLBACK_MODEL) and settings.AI_ASSISTANT_REASONING:
        return {"effort": settings.AI_ASSISTANT_REASONING}
    return None


async def stream_step(
    *, model: str, instructions: str, items: list[dict], tools: list[dict],
    on_delta: Callable[[str], Awaitable[None]], cache_key: str | None = None, tool_choice: str = "auto",
):
    """Один шаг агента со стримингом текста. Возвращает итоговый Response."""
    kwargs: dict[str, Any] = dict(
        model=model, instructions=instructions, input=items, stream=True, store=False,
        include=["reasoning.encrypted_content"],
    )
    reasoning = reasoning_for(model)
    if reasoning:
        kwargs["reasoning"] = reasoning
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = tool_choice
        kwargs["parallel_tool_calls"] = True
    if cache_key:
        kwargs["prompt_cache_key"] = cache_key
    final = None
    stream = await _client().responses.create(**kwargs)
    async for event in stream:
        etype = getattr(event, "type", "")
        if etype == "response.output_text.delta":
            await on_delta(event.delta)
        elif etype == "response.completed":
            final = event.response
        elif etype in ("response.failed", "response.incomplete"):
            final = getattr(event, "response", None)
            if etype == "response.failed":
                err = getattr(final, "error", None)
                raise LlmError(getattr(err, "message", None) or "Модель не ответила")
        elif etype == "error":
            raise LlmError(getattr(event, "message", "Ошибка модели"))
    if final is None:
        raise LlmError("Пустой ответ модели")
    return final


async def complete(*, model: str, instructions: str, text: str, max_output_tokens: int = 1200) -> tuple[str, Usage]:
    """Обычный вызов без инструментов (map/reduce сводок)."""
    resp = await _client().responses.create(
        model=model, instructions=instructions, input=text, store=False, max_output_tokens=max_output_tokens,
    )
    usage = Usage()
    usage.add(getattr(resp, "usage", None))
    return (resp.output_text or "").strip(), usage


async def classify(*, model: str, instructions: str, text: str, schema: dict, name: str = "route",
                   max_output_tokens: int = 400) -> tuple[dict, Usage]:
    """Строгий JSON-ответ (Structured Outputs Responses API): text.format = json_schema, strict."""
    import json

    kwargs: dict[str, Any] = dict(
        model=model, instructions=instructions, input=text, store=False, max_output_tokens=max_output_tokens,
        text={"format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}},
    )
    reasoning = reasoning_for(model)
    if reasoning:
        kwargs["reasoning"] = reasoning
    resp = await _client().responses.create(**kwargs)
    usage = Usage()
    usage.add(getattr(resp, "usage", None))
    try:
        return json.loads(resp.output_text or "{}"), usage
    except ValueError as e:
        raise LlmError("Классификатор вернул не JSON") from e


async def embed(texts: list[str]) -> tuple[list[list[float]], int]:
    """Эмбеддинги батчами по 100. Возвращает векторы и число токенов."""
    client = _client()
    vectors: list[list[float]] = []
    tokens = 0
    for i in range(0, len(texts), 100):
        resp = await client.embeddings.create(model=settings.AI_ASSISTANT_EMBEDDING_MODEL, input=texts[i:i + 100])
        vectors.extend(list(d.embedding) for d in resp.data)
        tokens += int(getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0)
    return vectors, tokens


_PARTIAL_LABEL = re.compile(r"[SUPN]\d*$")


class DeltaRestorer:
    """Подстановка имён в стрим: хвост, похожий на начало метки, придерживаем."""

    def __init__(self, restore: Callable[[str], str]):
        self._restore = restore
        self._buf = ""

    def push(self, delta: str) -> str:
        self._buf += delta
        m = _PARTIAL_LABEL.search(self._buf)
        cut = m.start() if m else len(self._buf)
        ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._restore(ready) if ready else ""

    def flush(self) -> str:
        ready, self._buf = self._buf, ""
        return self._restore(ready) if ready else ""
