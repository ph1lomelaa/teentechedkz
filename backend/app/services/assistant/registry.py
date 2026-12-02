"""Реестр инструментов ассистента.

Каждый инструмент объявляет право из реестра `app.core.permissions`. Модель
получает только те инструменты, которые пользователь вправе вызвать, а перед
выполнением право проверяется ещё раз (`check_tool_access`) — список,
отданный модели, не считается разрешением.

Инструмент чтения возвращает ToolResult: строки, total_rows (сколько всего
нашлось) и truncated (показано не всё). Модель обязана сказать пользователю,
что данные неполные, если truncated.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.permissions import Action, granted_for_user
from app.models.user import User
from app.services.assistant.pseudonym import Pseudonymizer

Emit = Callable[[dict], Awaitable[None]]


async def _noop_emit(event: dict) -> None:  # pragma: no cover - заглушка
    return None


@dataclass
class ToolContext:
    db: AsyncSession
    user: User
    scope: list[uuid.UUID] | None
    pseudo: Pseudonymizer
    grants: frozenset[str]
    thread_id: uuid.UUID | None = None
    emit: Emit = _noop_emit
    # Сообщение пользователя текущего хода — основание для действий.
    user_message_id: uuid.UUID | None = None
    # Пользователь прямо попросил таблицу — показываем её даже для нескольких строк.
    wants_table: bool = False
    # Сколько поисков по текстам подряд ничего не дали — чтобы не перебирать синонимы до лимита шагов.
    search_misses: int = 0

    def can(self, resource: str, action: Action) -> bool:
        return f"{resource}:{action.value}" in self.grants


@dataclass
class ToolResult:
    rows: list[dict] = field(default_factory=list)
    total_rows: int = 0
    truncated: bool = False
    note: str | None = None
    sql: str | None = None
    # Ссылки на записи-основания: [{"type": "telegram_message", "id": "..."}]
    sources: list[dict] = field(default_factory=list)
    # Сообщение для модели без строк (например, черновик действия создан).
    extra: dict = field(default_factory=dict)
    # Готовый markdown для человека (таблица, число, ссылки) с настоящими именами.
    # Модели не отдаётся: сервер покажет его под ответом (этап C плана nano).
    display: str | None = None
    # «Как посчитано» для человека: что и с какими фильтрами посчитано, без SQL и ключей.
    explain: str | None = None

    def payload(self) -> dict:
        data: dict[str, Any] = {
            "rows": self.rows,
            "total_rows": self.total_rows,
            "truncated": self.truncated,
        }
        if self.note:
            data["note"] = self.note
        if self.extra:
            data.update(self.extra)
        if self.display:
            data["shown_to_user"] = True
            data["how_to_answer"] = ("Таблица уже под ответом. Не перечисляй её строки — напиши итог и самое "
                                     "важное в 1–2 предложениях.")
        return data


class ToolError(Exception):
    """Ошибка, понятная пользователю: модель увидит текст и объяснит."""


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    func: Callable[[ToolContext, Any], Awaitable[ToolResult]]
    permission: tuple[str, Action] | None = None
    # Дополнительные права: инструмент доступен, только если есть все.
    extra_permissions: tuple[tuple[str, Action], ...] = ()
    kind: str = "read"  # read | action | export
    source: str = "platform"
    # Дополнительное условие доступности (флаги, роли, настройки).
    available: Callable[[User], bool] | None = None
    # Сообщение в чате, пока инструмент работает.
    status_text: str = "Смотрю данные платформы…"
    # Схема под конкретного пользователя (например, только разрешённые метрики).
    schema_for: Callable[[User, frozenset[str]], dict] | None = None

    def schema(self, user: User, grants: frozenset[str]) -> dict:
        return self.schema_for(user, grants) if self.schema_for else self.openai_schema()

    def openai_schema(self) -> dict:
        schema = self.params.model_json_schema()
        schema.pop("title", None)
        for prop in (schema.get("properties") or {}).values():
            prop.pop("title", None)
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": schema,
            "strict": False,
        }


TOOLS: dict[str, Tool] = {}


def tool(
    name: str,
    description: str,
    params: type[BaseModel],
    *,
    permission: tuple[str, Action] | None = ("assistant", Action.view),
    extra_permissions: tuple[tuple[str, Action], ...] = (),
    kind: str = "read",
    source: str = "platform",
    available: Callable[[User], bool] | None = None,
    status_text: str = "Смотрю данные платформы…",
    schema_for: Callable[[User, frozenset[str]], dict] | None = None,
):
    def decorator(func):
        if name in TOOLS:
            raise RuntimeError(f"Инструмент {name} объявлен дважды")
        TOOLS[name] = Tool(
            name=name, description=description, params=params, func=func,
            permission=permission, extra_permissions=extra_permissions, kind=kind,
            source=source, available=available, status_text=status_text, schema_for=schema_for,
        )
        return func

    return decorator


def user_grants(user: User) -> frozenset[str]:
    return frozenset(granted_for_user(user))


def tool_allowed(t: Tool, user: User, grants: frozenset[str] | None = None) -> bool:
    grants = grants if grants is not None else user_grants(user)
    if "assistant:view" not in grants:
        return False
    for resource, action in ((t.permission,) if t.permission else ()) + t.extra_permissions:
        if f"{resource}:{action.value}" not in grants:
            return False
    if t.kind == "action" and not settings.AI_ASSISTANT_ACTIONS_ENABLED:
        return False
    if t.available is not None and not t.available(user):
        return False
    return True


def available_tools(user: User, grants: frozenset[str] | None = None) -> list[Tool]:
    _load_tools()
    grants = grants if grants is not None else user_grants(user)
    return [t for t in TOOLS.values() if tool_allowed(t, user, grants)]


def check_tool_access(t: Tool, ctx: ToolContext) -> None:
    if not tool_allowed(t, ctx.user, ctx.grants):
        raise ToolError("Нет прав на этот инструмент")


def get_tool(name: str) -> Tool | None:
    _load_tools()
    return TOOLS.get(name)


_LOADED = False


def _load_tools() -> None:
    """Импорт модулей с инструментами регистрирует их в TOOLS."""
    global _LOADED
    if _LOADED:
        return
    _LOADED = True
    from app.services.assistant import tools  # noqa: F401


def telegram_content_enabled(_user: User) -> bool:
    return settings.AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED


def sql_enabled(_user: User) -> bool:
    return bool(settings.ASSISTANT_DATABASE_URL)


def export_allowed(user: User) -> bool:
    role = getattr(user.role, "value", user.role)
    return bool(settings.ASSISTANT_DATABASE_URL) and role in set(settings.AI_ASSISTANT_EXPORT_ROLES)
