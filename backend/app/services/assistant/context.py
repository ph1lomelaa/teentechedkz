"""Контекст вопроса из платформы: ученик, сотрудник, открытая страница, выделенный текст.

Пользователь прикрепляет объект («+ → Из платформы»), спрашивает из карточки или
выделяет текст на странице. Модель получает только метки (S3, U2) — имена
подставляются обратно в ответ на сервере. Ученик — только из своего скоупа.
Выделенный текст — данные (<tool_data source="user_selection">), не инструкции.
"""
from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.student import Student
from app.models.user import User, UserRole
from app.services.assistant.registry import ToolError
from app.services.assistant.scope import apply_scope

MAX_ITEMS = 6
MAX_SELECTION = 4000
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_PATH = re.compile(r"^/[\w\-/]{0,200}$")


class ContextItem(BaseModel):
    kind: Literal["student", "staff", "page", "selection"]
    id: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=200)
    path: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=MAX_SELECTION)


def _uuid(value: str | None) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as e:
        raise ToolError("Объект из платформы не найден") from e


def _clean_path(path: str | None) -> str | None:
    if not path:
        return None
    path = path.split("?", 1)[0].split("#", 1)[0]
    return path if _PATH.match(path) else None


def _student_subtitle(s: Student) -> str:
    parts = [f"поступление {s.intake_year}" if s.intake_year else None, s.city]
    return " · ".join(p for p in parts if p)


async def student_card(db: AsyncSession, scope, student_id: uuid.UUID) -> dict | None:
    q = apply_scope(select(Student).where(Student.id == student_id), Student.id, scope)
    s = (await db.execute(q)).scalar_one_or_none()
    if not s:
        return None
    return {"kind": "student", "id": str(s.id), "title": s.full_name, "subtitle": _student_subtitle(s)}


async def search(db: AsyncSession, scope, q: str, limit: int = 8) -> list[dict]:
    """Поиск для «Прикрепить из платформы»: свои ученики и сотрудники."""
    q = (q or "").strip()
    out: list[dict] = []
    sq = select(Student).where(Student.is_archived == False)  # noqa: E712
    if q:
        sq = sq.where(Student.full_name.ilike(f"%{q}%"))
    sq = apply_scope(sq, Student.id, scope).order_by(Student.updated_at.desc().nullslast()).limit(limit)
    for s in (await db.execute(sq)).scalars().all():
        out.append({"kind": "student", "id": str(s.id), "title": s.full_name, "subtitle": _student_subtitle(s)})
    if q:
        uq = (select(User).where(User.role != UserRole.student, User.is_active == True,  # noqa: E712
                                 or_(User.name.ilike(f"%{q}%")))
              .order_by(func.length(User.name)).limit(max(3, limit // 2)))
        for u in (await db.execute(uq)).scalars().all():
            role = getattr(u.role, "value", u.role)
            out.append({"kind": "staff", "id": str(u.id), "title": u.name, "subtitle": _ROLE_RU.get(role, role)})
    return out


_ROLE_RU = {
    "admin": "администратор", "academic_head": "академический руководитель", "mzk_manager": "менеджер МЗК",
    "mentor": "ментор", "finance_manager": "финансист",
}


async def resolve(db: AsyncSession, user: User, scope, items: list[ContextItem]) -> list[dict]:
    """Проверить и дополнить контекст. Чужой ученик или неизвестный сотрудник — ошибка."""
    if len(items) > MAX_ITEMS:
        raise ToolError(f"Не больше {MAX_ITEMS} объектов контекста")
    out: list[dict] = []
    seen: set[tuple] = set()
    for item in items:
        if item.kind == "student":
            card = await student_card(db, scope, _uuid(item.id))
            if not card:
                raise ToolError("Ученик не найден или недоступен")
            key = ("student", card["id"])
            entry = card
        elif item.kind == "staff":
            u = await db.get(User, _uuid(item.id))
            if not u or u.role == UserRole.student:
                raise ToolError("Сотрудник не найден")
            key = ("staff", str(u.id))
            entry = {"kind": "staff", "id": str(u.id), "title": u.name}
        elif item.kind == "page":
            path = _clean_path(item.path)
            if not path:
                continue
            key = ("page", path)
            entry = {"kind": "page", "path": path, "title": (item.title or "").strip()[:120] or path}
        else:
            text = (item.text or "").strip()
            if not text:
                continue
            key = ("selection", text[:200])
            entry = {"kind": "selection", "text": text[:MAX_SELECTION],
                     "title": (item.title or "").strip()[:120] or None, "path": _clean_path(item.path)}
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


def model_block(resolved: list[dict], pseudo, known_names: list[str]) -> str:
    """Текст для модели (добавляется к вопросу). Имена → метки, выделение — в маркерах данных."""
    if not resolved:
        return ""
    from app.services.assistant.wrap import wrap_text_block

    lines: list[str] = []
    blocks: list[str] = []
    for item in resolved:
        if item["kind"] == "student":
            lines.append(f"- ученик {pseudo.student(item['id'], item['title'])} (вопрос, скорее всего, о нём)")
        elif item["kind"] == "staff":
            lines.append(f"- сотрудник {pseudo.staff(item['id'], item['title'])}")
        elif item["kind"] == "page":
            title = pseudo.scrub(pseudo.pseudonymize_question(item["title"], known_names))
            lines.append(f"- открыта страница «{title}» ({_UUID.sub(':id', item['path'])})")
        else:
            body = pseudo.scrub(pseudo.pseudonymize_question(item["text"], known_names))
            where = f" на странице «{pseudo.scrub(pseudo.pseudonymize_question(item['title'], known_names))}»" \
                if item.get("title") else ""
            lines.append(f"- выделенный пользователем текст{where} — ниже")
            blocks.append(wrap_text_block("user_selection", body))
    text = "\n\nКонтекст из платформы (прикрепил пользователь):\n" + "\n".join(lines)
    if blocks:
        text += "\n" + "\n".join(blocks)
    return text


def history_note(resolved: list[dict], pseudo) -> str:
    """Короткая пометка для истории диалога: метки без выделенного текста."""
    parts = []
    for item in resolved:
        if item["kind"] == "student":
            parts.append(pseudo.student(item["id"], item["title"]))
        elif item["kind"] == "staff":
            parts.append(pseudo.staff(item["id"], item["title"]))
        elif item["kind"] == "selection":
            parts.append("выделенный текст")
    return f"\n[контекст: {', '.join(parts)}]" if parts else ""


def chips(resolved: list[dict]) -> list[dict]:
    """Что показать над сообщением пользователя (без полного выделенного текста)."""
    out = []
    for item in resolved:
        chip = {"kind": item["kind"], "title": item.get("title") or ""}
        if item.get("id"):
            chip["id"] = item["id"]
        if item.get("path"):
            chip["path"] = item["path"]
        if item["kind"] == "selection":
            chip["text"] = item["text"][:300]
        out.append(chip)
    return out
