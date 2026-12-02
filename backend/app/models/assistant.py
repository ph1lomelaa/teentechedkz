"""ИИ-ассистент платформы: диалоги, аудит вызовов, действия, выгрузки, расход.

План: ~/.claude/plans/recursive-juggling-owl-*.md (30.11.2026).
Ассистент только читает данные; запись идёт через assistant_actions и
подтверждение человеком (Этап 2).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AssistantThread(Base):
    __tablename__ = "assistant_threads"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # web | telegram
    channel: Mapped[str] = mapped_column(String(20), default="web", nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="Новый диалог", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    __table_args__ = (Index("ix_assistant_threads_user_updated", "user_id", "updated_at"),)


class AssistantMessage(Base):
    """Одна реплика диалога. role=tool — вызов инструмента (аудит и «Как посчитано»)."""

    __tablename__ = "assistant_messages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assistant_threads.id", ondelete="CASCADE"), index=True)
    # user | assistant | tool
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    # Текст для человека (имена восстановлены).
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # Тот же текст в псевдонимах — уходит в модель как история диалога.
    model_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tool_args: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # {"total_rows": int, "truncated": bool, "error": str?}
    tool_result_meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    sql_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Ответ ассистента: id tool-сообщений, на которых он построен.
    sources: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # Таблица соответствий псевдонимов, зашифрована (app.core.encryption).
    pseudonym_map_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_cached: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # Оценка ответа автором диалога: {"good": bool, "comment": str?, "at": iso}.
    feedback: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (Index("ix_assistant_messages_thread_created", "thread_id", "created_at"),)


class AssistantAction(Base):
    """Черновик действия. Пишет в предметные таблицы только confirm от автора."""

    __tablename__ = "assistant_actions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL"), nullable=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action_type: Mapped[str] = mapped_column(String(60), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    preview: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    # [{"type": "telegram_message", "id": "...", "label": "..."}]
    sources: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    # proposed | executing | executed | failed | cancelled | expired
    status: Mapped[str] = mapped_column(String(20), default="proposed", nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AssistantExport(Base):
    """Выгрузка в xlsx/csv. Файл живёт AI_ASSISTANT_EXPORT_TTL_MINUTES, запись остаётся в аудите."""

    __tablename__ = "assistant_exports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="SET NULL"), nullable=True
    )
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL"), nullable=True
    )
    sql_text: Mapped[str] = mapped_column(Text, nullable=False)
    file_format: Mapped[str] = mapped_column(String(10), default="xlsx", nullable=False)
    file_name: Mapped[str] = mapped_column(String(200), nullable=False)
    storage_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # ready | failed | deleted
    status: Mapped[str] = mapped_column(String(20), default="ready", nullable=False, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AssistantJob(Base):
    """Фоновая задача ассистента (большие сводки)."""

    __tablename__ = "assistant_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="CASCADE"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    # queued | running | done | failed
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    progress_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    result_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_meta: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AssistantDigest(Base):
    """Кеш map-сводки по одному источнику (чату/встрече) за период."""

    __tablename__ = "assistant_digests"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # telegram_chat | note_session
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    period_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_to: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Последнее сообщение в периоде: новое сообщение — новая сводка.
    last_item_id: Mapped[str] = mapped_column(String(80), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Сводка в псевдонимах (S12, P3): имена подставляются при выдаче.
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    __table_args__ = (
        UniqueConstraint(
            "source_type", "source_id", "period_from", "period_to", "last_item_id",
            name="uq_assistant_digests_key",
        ),
    )


class AssistantUsage(Base):
    """Суточный расход на пользователя: дневной лимит токенов и месячный бюджет."""

    __tablename__ = "assistant_usage"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    exports: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_in: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tokens_cached: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "day", name="uq_assistant_usage_user_day"),
        Index("ix_assistant_usage_day", "day"),
    )


class AssistantExample(Base):
    """Проверенный пример «вопрос → вызов инструмента» для промпта дешёвой модели.

    Источник — services/assistant/examples_data.py (source=builtin) или 👍 под
    ответом (source=feedback, approved=false до ручного одобрения). Эмбеддинг —
    массив double precision: примеров сотни, pgvector для них не нужен.
    """

    __tablename__ = "assistant_examples"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str] = mapped_column(String(40), nullable=False)
    call: Mapped[dict] = mapped_column(JSONB, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(ARRAY(DOUBLE_PRECISION), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # builtin | feedback
    source: Mapped[str] = mapped_column(String(20), default="builtin", nullable=False)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AssistantAttachment(Base):
    """Файл или фото, приложенные к вопросу ассистенту.

    Загружается до отправки вопроса (message_id пуст), привязывается к сообщению
    пользователя при отправке. Видит и скачивает только автор. Текст документов
    извлекается сразу (PDF, DOCX, XLSX, TXT); фото уходят модели как изображение.
    Непривязанные загрузки старше суток удаляет assistant_cleanup_loop.
    """

    __tablename__ = "assistant_attachments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_threads.id", ondelete="CASCADE"), nullable=True, index=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # image | document
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    extracted_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AssistantMemory(Base):
    """Поправка к ассистенту («как правильно») — память команды (v2, этап 5).

    Появляется из 👎 с комментарием (status=proposed). Админ или академ-хед подтверждает
    (approved) — и поправка попадает в контекст следующих вопросов: глобально или про
    упомянутых людей (entity_refs). Текст уходит модели псевдонимизированным.
    """

    __tablename__ = "assistant_memory"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # global — для всех; user — только автору поправки.
    scope: Mapped[str] = mapped_column(String(10), default="global", nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    # [{"kind": "student"|"staff", "id": "..."}] — люди, о которых поправка.
    entity_refs: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL"), nullable=True
    )
    # proposed | approved | rejected
    status: Mapped[str] = mapped_column(String(20), default="proposed", nullable=False, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
