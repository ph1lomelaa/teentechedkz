"""Векторный поиск по содержимому: транскрипты, конспекты, Telegram (план nano, этап H).

Нужен для «что говорили про X», когда точных слов в тексте нет. Работает
только при AI_ASSISTANT_VECTOR_ENABLED и установленном расширении pgvector;
без него инструменты ищут как раньше (trigram).

- Таблица public.assistant_embeddings создаётся DO-блоком: если расширения
  нет, миграция не падает (NOTICE), таблицы просто не будет.
- В OpenAI на эмбеддинг уходит псевдонимизированный текст (имена учеников и
  сотрудников заменены метками). В нашей базе фрагмент хранится как есть:
  при выдаче модели его псевдонимизирует карта текущего диалога.
- Права: фильтр по student_id в скоупе пользователя; фрагменты без ученика —
  только admin/academic_head (для записей встреч — ещё и автору).
"""
from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User, UserRole

logger = logging.getLogger(__name__)

DIM = 1536
SOURCE_TYPES = ("note_transcript", "student_note", "telegram_message")
TRANSCRIPT_CHUNK_CHARS = 3200  # ~800 токенов
NOTE_CHUNK_CHARS = 3200
TELEGRAM_WINDOW = 20
UNBOUND_ROLES = (UserRole.admin, UserRole.academic_head)

STATEMENTS: list[str] = [
    f"""DO $v$ BEGIN
  BEGIN
    CREATE EXTENSION IF NOT EXISTS vector;
  EXCEPTION WHEN OTHERS THEN
    RAISE NOTICE 'assistant: расширение pgvector недоступно — векторный поиск выключен (%)', SQLERRM;
    RETURN;
  END;
  CREATE TABLE IF NOT EXISTS public.assistant_embeddings (
    id uuid PRIMARY KEY,
    source_type varchar(40) NOT NULL,
    source_id uuid NOT NULL,
    student_id uuid NULL,
    owner_id uuid NULL,
    chunk_no integer NOT NULL DEFAULT 0,
    text text NOT NULL,
    embedding vector({DIM}) NOT NULL,
    embedding_model varchar(120) NOT NULL,
    source_at timestamptz NULL,
    source_updated_at timestamptz NULL,
    created_at timestamptz NOT NULL DEFAULT now()
  );
  CREATE INDEX IF NOT EXISTS ix_assistant_embeddings_hnsw
    ON public.assistant_embeddings USING hnsw (embedding vector_cosine_ops);
  CREATE INDEX IF NOT EXISTS ix_assistant_embeddings_source ON public.assistant_embeddings (source_type, source_id);
  CREATE INDEX IF NOT EXISTS ix_assistant_embeddings_student ON public.assistant_embeddings (student_id);
END $v$""",
]

DROP_STATEMENTS = ["DROP TABLE IF EXISTS public.assistant_embeddings"]


async def table_ready(db: AsyncSession) -> bool:
    return bool((await db.execute(text("SELECT to_regclass('public.assistant_embeddings') IS NOT NULL"))).scalar())


async def enabled(db: AsyncSession) -> bool:
    if not settings.AI_ASSISTANT_VECTOR_ENABLED:
        return False
    try:
        return await table_ready(db)
    except Exception:  # pragma: no cover
        return False


def vec_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


# ---------------------------------------------------------------- нарезка


@dataclass
class Chunk:
    source_type: str
    source_id: uuid.UUID
    chunk_no: int
    text: str
    student_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    source_at: datetime | None = None


def chunk_segments(segments: list[tuple[str | None, str]], size: int = TRANSCRIPT_CHUNK_CHARS) -> list[str]:
    """Сегменты транскрипта (спикер, текст) → окна ~size символов с перекрытием в один сегмент."""
    lines = [f"{sp}: {tx}" if sp else tx for sp, tx in segments if tx and tx.strip()]
    out: list[str] = []
    cur: list[str] = []
    length = 0
    for line in lines:
        if cur and length + len(line) > size:
            out.append("\n".join(cur))
            cur = [cur[-1]]
            length = len(cur[0])
        cur.append(line)
        length += len(line) + 1
    if cur and (not out or cur != [out[-1].split("\n")[-1]]):
        out.append("\n".join(cur))
    return out


def chunk_markdown(md: str, size: int = NOTE_CHUNK_CHARS) -> list[str]:
    """Конспект → куски по заголовкам markdown (длинный раздел режется по размеру)."""
    parts = re.split(r"(?m)^(?=#{1,4}\s)", md or "")
    out: list[str] = []
    for part in parts:
        part = part.strip()
        while len(part) > size:
            out.append(part[:size])
            part = part[size:]
        if part:
            out.append(part)
    return out


def chunk_messages(messages: list[str], window: int = TELEGRAM_WINDOW) -> list[str]:
    return ["\n".join(messages[i:i + window]) for i in range(0, len(messages), window) if messages[i:i + window]]


# ---------------------------------------------------------------- индексация


async def _pseudonymizer(db: AsyncSession):
    """Псевдонимизатор со всеми учениками и сотрудниками (как в digest._register_people)."""
    from app.models.student import Student
    from app.services.assistant.pseudonym import Pseudonymizer

    pseudo = Pseudonymizer()
    for sid, name in (await db.execute(select(Student.id, Student.full_name))).all():
        pseudo.student(sid, name)
    for uid, name in (await db.execute(select(User.id, User.name).where(User.role != UserRole.student))).all():
        pseudo.staff(uid, name)
    return pseudo


async def build_chunks(db: AsyncSession, source_type: str, source_id: uuid.UUID) -> list[Chunk]:
    if source_type == "note_transcript":
        from app.models.note_session import NoteSession
        from app.models.note_transcript import NoteTranscript

        ns = await db.get(NoteSession, source_id)
        if not ns:
            return []
        segs = (await db.execute(select(NoteTranscript.speaker, NoteTranscript.text)
                                 .where(NoteTranscript.session_id == ns.id).order_by(NoteTranscript.sequence_no))).all()
        return [Chunk(source_type, ns.id, i, t, ns.student_id, ns.created_by, ns.started_at)
                for i, t in enumerate(chunk_segments([(s.speaker, s.text) for s in segs]))]
    if source_type == "student_note":
        from app.models.student_note import StudentNote

        n = await db.get(StudentNote, source_id)
        if not n:
            return []
        body = f"# {n.title or ''}\n{n.summary_markdown or ''}"
        return [Chunk(source_type, n.id, i, t, n.student_id, n.created_by, n.created_at)
                for i, t in enumerate(chunk_markdown(body))]
    if source_type == "telegram_message":
        # source_id — сессия чата: окна по 20 сообщений одного чата.
        from app.models.telegram_chat_session import TelegramChatSession
        from app.models.telegram_message import TelegramMessage

        if not settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED:
            return []
        sess = await db.get(TelegramChatSession, source_id)
        if not sess:
            return []
        msgs = (await db.execute(select(TelegramMessage).where(TelegramMessage.session_id == sess.id)
                                 .order_by(TelegramMessage.created_at))).scalars().all()
        lines = [f"{'сотрудник' if m.sent_by_user_id else (m.sender_name or 'клиент')}: {m.raw_text}"
                 for m in msgs if m.raw_text]
        return [Chunk(source_type, sess.id, i, t, sess.student_id, None, None)
                for i, t in enumerate(chunk_messages(lines))]
    raise ValueError(f"Неизвестный источник {source_type}")


async def index_source(db: AsyncSession, source_type: str, source_id: uuid.UUID, *, pseudo=None) -> int:
    """Переиндексировать один источник: старые фрагменты удаляются, новые эмбеддятся."""
    if not await enabled(db):
        return 0
    from app.services.assistant import llm

    chunks = await build_chunks(db, source_type, source_id)
    await db.execute(text("DELETE FROM public.assistant_embeddings WHERE source_type = :t AND source_id = :i"),
                     {"t": source_type, "i": source_id})
    if not chunks:
        await db.commit()
        return 0
    pseudo = pseudo or await _pseudonymizer(db)
    texts = [pseudo.scrub(c.text) for c in chunks]
    vectors, _ = await llm.embed(texts)
    for c, v in zip(chunks, vectors):
        await db.execute(text(
            "INSERT INTO public.assistant_embeddings (id, source_type, source_id, student_id, owner_id, chunk_no, text, "
            "embedding, embedding_model, source_at) VALUES (:id, :t, :sid, :st, :ow, :n, :tx, CAST(:v AS vector), :m, :at)"
        ), {"id": uuid.uuid4(), "t": c.source_type, "sid": c.source_id, "st": c.student_id, "ow": c.owner_id,
            "n": c.chunk_no, "tx": c.text, "v": vec_literal(v), "m": settings.AI_ASSISTANT_EMBEDDING_MODEL,
            "at": c.source_at})
    await db.commit()
    return len(chunks)


async def backfill(db: AsyncSession, *, batch: int = 500) -> dict:
    """Проиндексировать то, чего ещё нет в assistant_embeddings (пакетами)."""
    if not await enabled(db):
        return {"skipped": "векторный поиск выключен или нет pgvector"}
    from app.models.note_session import NoteSession
    from app.models.student_note import StudentNote
    from app.models.telegram_chat_session import TelegramChatSession

    done = {}
    pseudo = await _pseudonymizer(db)
    sources = [("note_transcript", NoteSession.id), ("student_note", StudentNote.id)]
    if settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED:
        sources.append(("telegram_message", TelegramChatSession.id))
    for source_type, id_col in sources:
        indexed = set((await db.execute(text(
            "SELECT DISTINCT source_id FROM public.assistant_embeddings WHERE source_type = :t"), {"t": source_type}
        )).scalars().all())
        ids = [i for i in (await db.execute(select(id_col))).scalars().all() if i not in indexed][:batch]
        count = 0
        for i in ids:
            try:
                count += await index_source(db, source_type, i, pseudo=pseudo)
            except Exception:
                logger.exception("assistant vector: не удалось проиндексировать %s %s", source_type, i)
                await db.rollback()
        done[source_type] = {"sources": len(ids), "chunks": count}
        logger.info("assistant vector backfill %s: %s", source_type, done[source_type])
    return done


async def refresh_stale_telegram(db: AsyncSession, *, limit: int = 200) -> int:
    """Чаты, где после индексации появились сообщения, — переиндексировать."""
    if not await enabled(db) or not settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED:
        return 0
    ids = (await db.execute(text(
        "SELECT e.source_id FROM public.assistant_embeddings e WHERE e.source_type = 'telegram_message' "
        "GROUP BY e.source_id HAVING max(e.created_at) < "
        "(SELECT max(m.created_at) FROM public.telegram_messages m WHERE m.session_id = e.source_id) LIMIT :n"
    ), {"n": limit})).scalars().all()
    pseudo = await _pseudonymizer(db) if ids else None
    for i in ids:
        try:
            await index_source(db, "telegram_message", i, pseudo=pseudo)
        except Exception:
            logger.exception("assistant vector: не удалось обновить чат %s", i)
            await db.rollback()
    return len(ids)


# ---------------------------------------------------------------- поиск


def visibility_sql(user: User, scope: list[uuid.UUID] | None) -> tuple[str, dict]:
    """Условие видимости фрагментов — то же, что в инструментах (скоуп учеников)."""
    params: dict = {"me": user.id}
    if scope is None:
        if user.role in UNBOUND_ROLES:
            return "TRUE", params
        return "(student_id IS NOT NULL OR owner_id = :me)", params
    params["scope"] = list(scope)
    return "(student_id = ANY(:scope) OR (student_id IS NULL AND owner_id = :me))", params


async def search(db: AsyncSession, user: User, scope: list[uuid.UUID] | None, query: str, *,
                 source_types: tuple[str, ...], student_id: uuid.UUID | None = None, k: int = 20,
                 since: datetime | None = None, until: datetime | None = None) -> list[dict]:
    """Топ-k фрагментов по косинусной близости с фильтром прав. query — уже в псевдонимах."""
    from app.services.assistant import llm

    vectors, _ = await llm.embed([query])
    cond, params = visibility_sql(user, scope)
    where = [cond, "source_type = ANY(:types)"]
    params.update({"q": vec_literal(vectors[0]), "types": list(source_types), "k": k})
    if student_id:
        where.append("student_id = :student")
        params["student"] = student_id
    if since:
        where.append("(source_at IS NULL OR source_at >= :since)")
        params["since"] = since
    if until:
        where.append("(source_at IS NULL OR source_at < :until)")
        params["until"] = until
    rows = (await db.execute(text(
        "SELECT source_type, source_id, student_id, chunk_no, text, source_at, "
        "1 - (embedding <=> CAST(:q AS vector)) AS score FROM public.assistant_embeddings "
        f"WHERE {' AND '.join(where)} ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k"
    ), params)).mappings().all()
    return [dict(r) for r in rows]


def rrf(*ranked: list[dict], key, k: int = 60, limit: int = 8) -> list[dict]:
    """Reciprocal rank fusion: объединить списки разных поисков без общих шкал."""
    scores: dict = {}
    items: dict = {}
    for lst in ranked:
        for pos, item in enumerate(lst):
            kk = key(item)
            scores[kk] = scores.get(kk, 0.0) + 1.0 / (k + pos + 1)
            items.setdefault(kk, item)
    order = sorted(scores, key=lambda x: scores[x], reverse=True)
    return [items[x] for x in order[:limit]]
