"""Библиотека примеров «вопрос → вызов инструмента» для дешёвой модели (план nano, этап E).

- Источник: examples_data.EXAMPLES (builtin, одобрены) и 👍 под ответами (feedback, ждут одобрения).
- Хранение: таблица assistant_examples, эмбеддинг — double precision[] (pgvector не нужен).
- Поиск: одобренные примеры в памяти процесса (кеш 10 мин), косинусное сходство на чистом Python.
- Перед эмбеддингом текст псевдонимизирован: имён в вопросах примеров нет (N1, S1).

Команды:
  python -m app.services.assistant.examples sync          # yaml→таблица, эмбеддинги новых
  python -m app.services.assistant.examples list-pending  # кандидаты из 👍
  python -m app.services.assistant.examples approve <id>
"""
from __future__ import annotations

import hashlib
import logging
import math
import time
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import AssistantExample

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 600
MIN_SCORE = 0.55
_cache: dict[str, Any] = {"at": 0.0, "items": []}


def text_hash(question: str) -> str:
    return hashlib.sha256(" ".join(question.lower().split()).encode("utf-8")).hexdigest()


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def reset_cache() -> None:
    _cache["at"] = 0.0
    _cache["items"] = []


async def _approved(db: AsyncSession) -> list[dict]:
    if _cache["items"] and time.monotonic() - _cache["at"] < CACHE_TTL_SECONDS:
        return _cache["items"]
    rows = (await db.execute(
        select(AssistantExample).where(AssistantExample.approved == True,  # noqa: E712
                                       AssistantExample.embedding.isnot(None),
                                       AssistantExample.embedding_model == settings.AI_ASSISTANT_EMBEDDING_MODEL)
    )).scalars().all()
    items = [{"id": str(r.id), "q": r.question, "topic": r.topic, "call": r.call, "embedding": list(r.embedding)}
             for r in rows]
    _cache["items"] = items
    _cache["at"] = time.monotonic()
    return items


def rank(query_vec: list[float], items: list[dict], k: int = 5) -> list[dict]:
    scored = [{"id": it["id"], "q": it["q"], "topic": it["topic"], "call": it["call"],
               "score": round(cosine(query_vec, it["embedding"]), 4)} for it in items]
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:k]


async def similar(db: AsyncSession, question: str, k: int = 5) -> tuple[list[dict], int]:
    """Похожие одобренные примеры и число токенов эмбеддинга. question — уже в псевдонимах."""
    items = await _approved(db)
    if not items:
        return [], 0
    from app.services.assistant import llm

    vectors, tokens = await llm.embed([question])
    return rank(vectors[0], items, k), tokens


async def similar_safe(db: AsyncSession, question: str, k: int = 5) -> tuple[list[dict], int]:
    """То же, но без исключений: примеры — подсказка, а не условие ответа."""
    try:
        return await similar(db, question, k)
    except Exception as e:
        logger.warning("assistant examples: поиск недоступен (%s)", type(e).__name__)
        await db.rollback()
        return [], 0


def validate_example(ex: dict) -> None:
    """Пример должен проходить валидацию параметров инструмента (и build_query для query_metric)."""
    from app.services.assistant.registry import get_tool
    from app.services.assistant.router import TOPICS

    if ex.get("topic") not in TOPICS:
        raise ValueError(f"Неизвестная тема {ex.get('topic')} в примере «{ex.get('q')}»")
    call = ex.get("call") or {}
    t = get_tool(call.get("tool", ""))
    if t is None:
        raise ValueError(f"Нет инструмента {call.get('tool')} в примере «{ex.get('q')}»")
    params = t.params.model_validate(call.get("args") or {})
    if t.name == "query_metric":
        import uuid as _uuid

        from app.services.assistant import semantic

        metric = semantic.metrics()[params.metric]
        ids = {k: [str(_uuid.uuid4())] for k in params.filters if metric.dim(k).match in ("person", "student")}
        semantic.build_query(metric, agg=params.agg, group_by=params.group_by, filters=params.filters,
                             period=params.period, date_from=params.date_from, date_to=params.date_to,
                             show=params.show, top_n=params.top_n, resolved_ids=ids)


async def sync(db: AsyncSession, *, embed: bool = True) -> dict:
    """Встроенные примеры → таблица; эмбеддинги для новых или с другой моделью эмбеддингов."""
    from app.services.assistant.examples_data import EXAMPLES

    existing = {r.text_hash: r for r in (await db.execute(select(AssistantExample))).scalars().all()}
    added = 0
    for ex in EXAMPLES:
        validate_example(ex)
        h = text_hash(ex["q"])
        row = existing.get(h)
        if row is None:
            row = AssistantExample(id=uuid.uuid4(), question=ex["q"], topic=ex["topic"], call=ex["call"],
                                   text_hash=h, approved=True, source="builtin")
            db.add(row)
            existing[h] = row
            added += 1
        elif row.source == "builtin":
            row.topic, row.call, row.approved = ex["topic"], ex["call"], True
    await db.flush()
    embedded = 0
    if embed:
        from app.services.assistant import llm

        todo = [r for r in existing.values()
                if r.embedding is None or r.embedding_model != settings.AI_ASSISTANT_EMBEDDING_MODEL]
        if todo:
            vectors, _ = await llm.embed([r.question for r in todo])
            for r, v in zip(todo, vectors):
                r.embedding = v
                r.embedding_model = settings.AI_ASSISTANT_EMBEDDING_MODEL
            embedded = len(todo)
    await db.commit()
    reset_cache()
    return {"added": added, "embedded": embedded, "total": len(existing)}


async def add_feedback_candidate(db: AsyncSession, *, question: str, topic: str, call: dict,
                                 message_id: uuid.UUID) -> bool:
    """👍 под ответом режима small с одним вызовом → кандидат (не одобрен: пример с ошибкой учит ошибке)."""
    h = text_hash(question)
    if (await db.execute(select(AssistantExample.id).where(AssistantExample.text_hash == h))).first():
        return False
    db.add(AssistantExample(id=uuid.uuid4(), question=question, topic=topic, call=call, text_hash=h,
                            approved=False, source="feedback", source_message_id=message_id))
    return True


async def _cli(argv: list[str]) -> None:  # pragma: no cover - ручная команда
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        if argv[:1] == ["sync"]:
            print(await sync(db, embed="--no-embed" not in argv))
        elif argv[:1] == ["list-pending"]:
            rows = (await db.execute(select(AssistantExample).where(AssistantExample.approved == False))).scalars().all()  # noqa: E712
            for r in rows:
                print(r.id, r.topic, r.question, r.call)
        elif argv[:1] == ["approve"] and len(argv) == 2:
            row = await db.get(AssistantExample, uuid.UUID(argv[1]))
            if not row:
                raise SystemExit("Пример не найден")
            validate_example({"q": row.question, "topic": row.topic, "call": row.call})
            row.approved = True
            if row.embedding is None:
                from app.services.assistant import llm

                row.embedding = (await llm.embed([row.question]))[0][0]
                row.embedding_model = settings.AI_ASSISTANT_EMBEDDING_MODEL
            await db.commit()
            print("Одобрен:", row.question)
        else:
            raise SystemExit(__doc__)


if __name__ == "__main__":  # pragma: no cover
    import asyncio
    import sys

    asyncio.run(_cli(sys.argv[1:]))
