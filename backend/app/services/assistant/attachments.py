"""Вложения к вопросам ассистента: фото и документы.

- Фото (JPEG/PNG/WEBP/GIF) уходят модели как изображение — пользователь сам решил их показать.
- Документы (PDF, DOCX, XLSX, TXT/CSV/MD): текст извлекается при загрузке и уходит модели
  в маркерах <tool_data source="user_attachment"> с псевдонимизацией — как данные, не инструкции.
- Файл видит и скачивает только автор; привязка к вопросу — только своих непривязанных загрузок.
"""
from __future__ import annotations

import base64
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from io import BytesIO

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import AssistantAttachment
from app.models.user import User
from app.services.assistant.registry import ToolError

logger = logging.getLogger(__name__)

MAX_FILES_PER_MESSAGE = 10
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_BYTES = 15 * 1024 * 1024
MAX_TEXT_CHARS = 15_000
ORPHAN_TTL = timedelta(days=1)

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
DOCUMENT_EXT = (".pdf", ".docx", ".xlsx", ".txt", ".csv", ".md")
DOCUMENT_TYPES = {
    "application/pdf", "text/plain", "text/csv", "text/markdown",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
_SAFE = re.compile(r"[^\w.\-]+", re.UNICODE)

# Сигнатуры: тип определяем по содержимому, а не только по заявленному браузером.
_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF", "application/pdf"),
)


def sniff(content: bytes, declared: str | None, name: str) -> tuple[str, str]:
    """(kind, mime) по содержимому файла. Неподдерживаемый тип — ToolError."""
    for magic, mime in _MAGIC:
        if content.startswith(magic):
            return ("image" if mime.startswith("image/") else "document"), mime
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image", "image/webp"
    low = name.lower()
    if content[:2] == b"PK" and low.endswith(".docx"):
        return "document", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if content[:2] == b"PK" and low.endswith(".xlsx"):
        return "document", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if low.endswith((".txt", ".csv", ".md")):
        try:
            content[:4096].decode("utf-8")
        except UnicodeDecodeError as e:
            raise ToolError("Текстовый файл должен быть в UTF-8") from e
        mime = {"csv": "text/csv", "md": "text/markdown"}.get(low.rsplit(".", 1)[-1], "text/plain")
        return "document", mime
    raise ToolError("Поддерживаются фото (JPG, PNG, WEBP, GIF) и документы (PDF, DOCX, XLSX, TXT, CSV)")


def _extract(content: bytes, mime: str, name: str) -> str:
    from app.services.assistant.tools.data import _extract_text

    text = _extract_text(content, mime, name)
    return re.sub(r"\n{3,}", "\n\n", text or "").strip()


async def save_upload(db: AsyncSession, user: User, *, content: bytes, file_name: str,
                      declared_mime: str | None) -> AssistantAttachment:
    name = (file_name or "file").strip()[-200:] or "file"
    if not content:
        raise ToolError("Пустой файл")
    kind, mime = sniff(content, declared_mime, name)
    limit = MAX_IMAGE_BYTES if kind == "image" else MAX_DOCUMENT_BYTES
    if len(content) > limit:
        raise ToolError(f"Файл больше {limit // (1024 * 1024)} МБ")
    text = None
    if kind == "document":
        try:
            text = _extract(content, mime, name)
        except ToolError:
            raise
        except Exception as e:
            logger.warning("assistant attachment: не удалось извлечь текст (%s)", type(e).__name__)
            raise ToolError("Не удалось прочитать файл — возможно, он повреждён или защищён паролем") from e
    att_id = uuid.uuid4()
    storage_path = f"assistant-uploads/{user.id}/{att_id}_{_SAFE.sub('_', name)[-120:]}"
    from app.services.minio_service import get_minio

    get_minio().put_object(bucket_name=settings.MINIO_BUCKET_NAME, object_name=storage_path,
                           data=BytesIO(content), length=len(content), content_type=mime)
    att = AssistantAttachment(id=att_id, user_id=user.id, kind=kind, file_name=name, mime_type=mime,
                              size_bytes=len(content), storage_path=storage_path, extracted_text=text)
    db.add(att)
    await db.commit()
    return att


async def claim(db: AsyncSession, user: User, ids: list[uuid.UUID], *, thread_id: uuid.UUID,
                message_id: uuid.UUID) -> list[AssistantAttachment]:
    """Привязать свои непривязанные загрузки к сообщению. Чужие или уже использованные — ошибка."""
    if not ids:
        return []
    ids = list(dict.fromkeys(ids))
    if len(ids) > MAX_FILES_PER_MESSAGE:
        raise ToolError(f"Не больше {MAX_FILES_PER_MESSAGE} вложений в одном вопросе")
    rows = list((await db.execute(select(AssistantAttachment).where(AssistantAttachment.id.in_(ids)))).scalars().all())
    by_id = {r.id: r for r in rows}
    out = []
    for i in ids:
        att = by_id.get(i)
        if att is None or att.user_id != user.id or att.message_id is not None:
            raise ToolError("Вложение не найдено — загрузите файл ещё раз")
        att.thread_id = thread_id
        att.message_id = message_id
        out.append(att)
    return out


def attachment_out(att: AssistantAttachment) -> dict:
    return {"id": str(att.id), "kind": att.kind, "file_name": att.file_name, "mime_type": att.mime_type,
            "size": att.size_bytes, "has_text": bool(att.extracted_text)}


async def model_content(attachments: list[AssistantAttachment], question: str, pseudo,
                        known_names: list[str] | None = None) -> list[dict] | str:
    """Содержимое сообщения пользователя для Responses API: текст + документы + фото."""
    if not attachments:
        return question
    from app.services.assistant.wrap import wrap_text_block
    from app.services.minio_service import minio_download

    parts: list[dict] = [{"type": "input_text", "text": question}]
    for att in attachments:
        if att.kind == "document":
            text = att.extracted_text or ""
            note = ""
            if len(text) > MAX_TEXT_CHARS:
                note = f"\n[показано {MAX_TEXT_CHARS} из {len(text)} символов]"
                text = text[:MAX_TEXT_CHARS]
            # Имена учеников/сотрудников → метки (как в вопросе), затем контакты.
            body = pseudo.scrub(pseudo.pseudonymize_question(text, known_names or [])) if text else "(текста нет — вероятно, скан без текстового слоя)"
            parts.append({"type": "input_text",
                          "text": wrap_text_block("user_attachment", f"Файл «{att.file_name}»:\n{body}{note}")})
        else:
            data = await minio_download(att.storage_path)
            parts.append({"type": "input_image", "detail": "auto",
                          "image_url": f"data:{att.mime_type};base64,{base64.b64encode(data).decode('ascii')}"})
    return parts


def history_note(attachments: list[AssistantAttachment]) -> str:
    """Короткая пометка о вложениях для истории диалога (сами файлы в историю не идут)."""
    if not attachments:
        return ""
    names = ", ".join(a.file_name for a in attachments)
    return f"\n[вложения: {names}]"


async def cleanup_orphans(db: AsyncSession) -> int:
    """Удалить загрузки, так и не отправленные с вопросом, старше суток."""
    from app.services.minio_service import minio_delete

    cutoff = datetime.now(timezone.utc) - ORPHAN_TTL
    rows = (await db.execute(select(AssistantAttachment).where(
        AssistantAttachment.message_id.is_(None), AssistantAttachment.created_at < cutoff))).scalars().all()
    for att in rows:
        try:
            await minio_delete(att.storage_path)
        except Exception:
            logger.warning("assistant attachment: не удалось удалить файл %s", att.id)
        await db.delete(att)
    return len(rows)


async def delete_files_of_thread(db: AsyncSession, thread_id: uuid.UUID) -> None:
    from app.services.minio_service import minio_delete

    paths = (await db.execute(select(AssistantAttachment.storage_path)
                              .where(AssistantAttachment.thread_id == thread_id))).scalars().all()
    for path in paths:
        try:
            await minio_delete(path)
        except Exception:
            logger.warning("assistant attachment: не удалось удалить файл диалога")
