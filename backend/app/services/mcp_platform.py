"""Платформа целиком для Claude через MCP: справочник, каталог действий, чтение и изменения.

Чтение и изменения идут через обычный API платформы, вызванный изнутри процесса от имени того же
сотрудника (короткий access-токен с его id и auth_version). Поэтому работают те же права, скоупы
«мои ученики», гейты (регламент, временный пароль) и проверки данных, что и при работе руками в
интерфейсе: Claude не может сделать ничего, чего человек не может сам.

Изменения — в два шага: `platform_prepare_change` записывает черновик (assistant_actions, статус
proposed, 15 минут) и показывает, что будет сделано и как запись выглядит сейчас; выполняет его
только `platform_confirm_change` после явного согласия пользователя в чате. Для подтверждения нужно
отдельное право assistant_mcp:edit.

Закрыто совсем: вход и пароли, OAuth/MCP, публичные формы, вебхуки, сокет, права доступа и
учётные записи сотрудников, пароли admission-порталов ученика (credentials), внутренности ассистента.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import Action, allows
from app.core.security import create_access_token
from app.models.assistant import AssistantAction
from app.models.user import User

API = "/api/v1"
READ_METHODS = {"GET"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CONFIRM_MINUTES = 15
MAX_TEXT = 60_000

# Разделы API, закрытые для Claude целиком (и чтение, и изменения).
DENY_SECTIONS = {
    "auth", "oauth", "mcp", "public", "webhooks", "telegram", "ws", "credentials", "assistant",
}
# Разделы, которые Claude может читать, но не менять.
READ_ONLY_SECTIONS = {"permissions", "users", "security-incidents", "audit"}

SECTION_TITLES = {
    "students": "Ученики (общая база, карточка, команда, статусы)",
    "mentor-assignments": "Команда ученика: менторы, МЗК, ведущий",
    "roadmaps": "Roadmap ученика", "stages": "Этапы roadmap", "roadmap-tasks": "Задачи roadmap",
    "roadmap-subtasks": "Подзадачи roadmap", "roadmap-templates": "Шаблоны дорожных карт",
    "learner-tasks": "Задачи ученикам", "tasks": "Задачи сотрудникам (задачи менторов)",
    "meetings": "Встречи", "notes": "Конспекты встреч", "note-sessions": "Запись и конспект встречи",
    "applications": "Заявки в вузы", "student-universities": "Вузы ученика (избранные, шортлист)",
    "universities": "Справочник вузов", "countries": "Справочник стран", "scholarships": "Стипендии",
    "activities": "Portfolio UP: активности и участие", "activity-import": "Импорт активностей",
    "portfolio": "Портфолио", "portfolio-documents": "Документы портфолио",
    "documents": "Документы ученика", "questionnaires": "Анкеты", "questionnaire-templates": "Шаблоны анкет",
    "finance": "Финансы: платежи, график, остаток, проверка, отчёты", "payments": "Платежи",
    "contracts": "Договоры", "contract-addenda": "Дополнительные соглашения", "acts": "Акты",
    "trustme": "TrustMe (подписание договоров)", "refund-cases": "Возвратные кейсы", "services": "Услуги",
    "telegram-chats": "Telegram-чаты учеников", "conversations": "Чаты платформы",
    "communications": "Коммуникации", "complaints": "Обращения", "notifications": "Уведомления",
    "message-attachments": "Вложения сообщений",
    "agreements": "Регламенты", "checkins": "Чекины (отметки команды)", "mzk-quality": "Качество МЗК (ОКК)",
    "mentor-stage-rewards": "Вознаграждения менторов", "mentor-task-penalties": "Штрафы менторов",
    "reward-rules": "Правила вознаграждений", "responsibilities": "Кто за что отвечает",
    "knowledge-articles": "База знаний", "guardians": "Родители и опекуны",
    "emergency-contacts": "Экстренные контакты", "confidential-notes": "Конфиденциальные заметки",
    "history": "История изменений", "notion": "Notion: пайплайн, сверка", "sync": "Синхронизации",
    "integrations": "Интеграции", "export": "Выгрузки", "workspace": "Кабинет сотрудника",
    "portal": "Кабинет ученика", "access-requests": "Заявки на доступ", "users": "Сотрудники и пользователи",
    "permissions": "Права доступа", "security-incidents": "Инциденты безопасности", "audit": "Журнал действий",
}


def can_edit(user: User) -> bool:
    grants = getattr(user, "permission_grants", None) or []
    return bool(user.is_active) and (allows(resource="assistant_mcp", action=Action.edit, role=user.role)
                                     or "assistant_mcp:edit" in grants)


def _section(path: str) -> str:
    rest = path[len(API):].strip("/")
    return rest.split("/", 1)[0] if rest else ""


def _allowed(path: str, method: str) -> str | None:
    """None — можно; иначе причина отказа."""
    if not path.startswith(API + "/"):
        return "Адрес должен начинаться с /api/v1/"
    sec = _section(path)
    if sec in DENY_SECTIONS:
        return f"Раздел «{sec}» недоступен через Claude"
    if method in WRITE_METHODS and sec in READ_ONLY_SECTIONS:
        return f"Раздел «{sec}» через Claude можно только смотреть — меняйте в интерфейсе платформы"
    return None


# ---------------------------------------------------------------- каталог из OpenAPI
def _app():
    from app.main import app

    return app


def _resolve(schema: dict, comps: dict, depth: int = 0) -> dict:
    if depth > 4 or not isinstance(schema, dict):
        return {}
    if "$ref" in schema:
        return _resolve(comps.get(schema["$ref"].rsplit("/", 1)[-1], {}), comps, depth + 1)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            for s in schema[key]:
                r = _resolve(s, comps, depth + 1)
                if r.get("type") != "null" and r:
                    return r
    return schema


def _type_str(schema: dict, comps: dict) -> str:
    s = _resolve(schema, comps)
    if "enum" in s:
        return "|".join(map(str, s["enum"][:12]))
    t = s.get("type") or ("object" if "properties" in s else "any")
    if t == "array":
        return "[" + _type_str(s.get("items", {}), comps) + "]"
    if s.get("format"):
        return f"{t}:{s['format']}"
    return t


def _body_fields(op: dict, comps: dict) -> tuple[str | None, list[dict]]:
    rb = op.get("requestBody") or {}
    content = rb.get("content") or {}
    if not content:
        return None, []
    if "application/json" not in content:
        return next(iter(content)), []
    s = _resolve(content["application/json"].get("schema", {}), comps)
    req = set(s.get("required") or [])
    fields = []
    for name, f in (s.get("properties") or {}).items():
        rf = _resolve(f, comps)
        fields.append({"name": name, "type": _type_str(f, comps), "required": name in req,
                       **({"title": rf.get("description") or rf.get("title")} if rf.get("description") else {})})
    return "application/json", fields


@lru_cache(maxsize=1)
def catalog() -> list[dict]:
    spec = _app().openapi()
    comps = (spec.get("components") or {}).get("schemas") or {}
    out = []
    for path, ops in (spec.get("paths") or {}).items():
        for method, op in ops.items():
            m = method.upper()
            if m not in READ_METHODS | WRITE_METHODS or _allowed(path, "GET"):
                continue
            ctype, body = _body_fields(op, comps)
            doc = (op.get("description") or "").strip().split("\n\n")[0].strip()
            params = [{"name": p["name"], "in": p["in"], "required": p.get("required", False),
                       "type": _type_str(p.get("schema", {}), comps)}
                      for p in op.get("parameters") or [] if p.get("in") in ("path", "query")]
            out.append({
                "method": m, "path": path, "section": _section(path),
                "summary": op.get("summary") or op.get("operationId") or "",
                "doc": doc[:400], "params": params, "body": body, "content_type": ctype,
                "kind": "read" if m in READ_METHODS else ("change" if not _allowed(path, m) else "closed"),
            })
    return out


def _route_regex(path: str) -> re.Pattern:
    return re.compile("^" + re.sub(r"\{[^}]+\}", r"[^/]+", re.escape(path).replace(r"\{", "{").replace(r"\}", "}"))
                      + "$")


@lru_cache(maxsize=1)
def _routes() -> list[tuple[re.Pattern, dict]]:
    items = sorted(catalog(), key=lambda e: e["path"].count("{"))  # точные пути раньше шаблонов
    return [(_route_regex(e["path"]), e) for e in items]


def match(method: str, path: str) -> dict | None:
    for rx, e in _routes():
        if e["method"] == method and rx.match(path):
            return e
    return None


def _words(text: str) -> list[str]:
    return [w[:5] for w in re.findall(r"[\wё-]+", text.lower().replace("ё", "е")) if len(w) >= 3]


def search_catalog(query: str = "", section: str = "", kind: str = "", limit: int = 40) -> dict:
    items = catalog()
    if not query and not section:
        secs: dict[str, dict] = {}
        for e in items:
            s = secs.setdefault(e["section"], {"section": e["section"], "title": SECTION_TITLES.get(e["section"], ""),
                                               "read": 0, "change": 0})
            s["read" if e["kind"] == "read" else "change"] += 1 if e["kind"] != "closed" else 0
        return {"hint": "Укажите section или query, чтобы увидеть действия раздела с полями.",
                "sections": sorted(secs.values(), key=lambda s: s["section"])}
    words = _words(query)
    scored = []
    for e in items:
        if section and e["section"] != section:
            continue
        if kind and e["kind"] != kind:
            continue
        hay = " ".join([e["path"], e["summary"], e["doc"], SECTION_TITLES.get(e["section"], ""),
                        " ".join(f["name"] for f in e["body"])]).lower().replace("ё", "е")
        score = sum(1 for w in words if w in hay) if words else 1
        if score:
            scored.append((score, e))
    scored.sort(key=lambda x: (-x[0], x[1]["path"], x[1]["method"]))
    found = [e for _, e in scored]
    return {"total": len(found), "shown": min(len(found), limit), "endpoints": found[:limit]}


# ---------------------------------------------------------------- вызов API от имени пользователя
async def call_api(user: User, method: str, path: str, query: dict | None = None, body: Any = None) -> dict:
    token = create_access_token({"sub": str(user.id), "role": user.role.value,
                                 "av": getattr(user, "auth_version", 0) or 0})
    transport = httpx.ASGITransport(app=_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://mcp.internal", timeout=120) as client:
        resp = await client.request(method, path, params={k: v for k, v in (query or {}).items() if v is not None},
                                    json=body if method in WRITE_METHODS and body is not None else None,
                                    headers={"Authorization": f"Bearer {token}", "X-Requested-Via": "mcp"})
    ctype = resp.headers.get("content-type", "")
    if "json" in ctype:
        try:
            data = resp.json()
        except ValueError:
            data = resp.text
    elif ctype.startswith("text/"):
        data = resp.text
    else:
        name = resp.headers.get("content-disposition", "")
        data = f"(файл {ctype or 'без типа'}, {len(resp.content)} байт{(', ' + name) if name else ''} — "
        data += "скачать его можно в интерфейсе платформы)"
    return {"status": resp.status_code, "ok": resp.is_success, "data": data}


def to_text(obj: Any) -> str:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "\n…(обрезано: сузьте запрос — фильтры, limit, конкретный id)"
    return text


def _norm_path(path: str) -> str:
    path = (path or "").strip()
    if path.startswith("http"):
        path = "/" + path.split("://", 1)[-1].split("/", 1)[-1]
    if not path.startswith(API):
        path = API + "/" + path.lstrip("/")
    return path.split("?", 1)[0].rstrip("/") or path


async def read(user: User, path: str, query: dict | None) -> dict:
    path = _norm_path(path)
    if reason := _allowed(path, "GET"):
        return {"error": reason}
    if match("GET", path) is None:
        return {"error": f"Нет такого адреса для чтения: GET {path}. Найдите нужный в platform_api_catalog."}
    return await call_api(user, "GET", path, query)


async def prepare(db: AsyncSession, user: User, method: str, path: str, query: dict | None, body: Any,
                  summary: str) -> dict:
    method = (method or "").upper()
    path = _norm_path(path)
    if method not in WRITE_METHODS:
        return {"error": "Метод изменения — POST, PUT, PATCH или DELETE. Для чтения — platform_api_read."}
    if reason := _allowed(path, method):
        return {"error": reason}
    if not can_edit(user):
        return {"error": "У вас нет права менять данные через Claude (assistant_mcp: изменение). "
                         "Его выдаёт администратор в «Права доступа»."}
    ep = match(method, path)
    if ep is None:
        return {"error": f"Нет такого действия: {method} {path}. Найдите нужное в platform_api_catalog."}
    if ep["content_type"] and ep["content_type"] != "application/json":
        return {"error": "Это действие принимает файл — сделайте его в интерфейсе платформы."}
    missing = [f["name"] for f in ep["body"] if f["required"] and not (isinstance(body, dict) and f["name"] in body)]
    if missing:
        return {"error": f"Не хватает обязательных полей: {', '.join(missing)}", "fields": ep["body"]}
    before = None
    if method in {"PUT", "PATCH", "DELETE"} and match("GET", path):
        cur = await call_api(user, "GET", path)
        if cur["ok"]:
            before = cur["data"]
    now = datetime.now(timezone.utc)
    action = AssistantAction(
        user_id=user.id, action_type="mcp:change",
        payload={"method": method, "path": path, "query": query or {}, "body": body},
        preview={"source": "mcp", "summary": summary, "endpoint": ep["summary"], "doc": ep["doc"]},
        status="proposed", expires_at=now + timedelta(minutes=CONFIRM_MINUTES))
    db.add(action)
    await db.commit()
    return {
        "confirm_id": str(action.id), "expires_in_minutes": CONFIRM_MINUTES,
        "will_do": {"what": summary, "action": f"{method} {path}", "endpoint": ep["summary"], "doc": ep["doc"],
                    "query": query or {}, "body": body},
        "current_state": before,
        "next_step": "Покажите пользователю, что именно изменится (и как сейчас), и спросите явное «да». "
                     "Только после согласия вызовите platform_confirm_change с этим confirm_id.",
    }


async def confirm(db: AsyncSession, user: User, confirm_id: str) -> dict:
    try:
        aid = uuid.UUID(str(confirm_id))
    except ValueError:
        return {"error": "Неверный confirm_id"}
    action = await db.get(AssistantAction, aid)
    if action is None or action.user_id != user.id or action.action_type != "mcp:change":
        return {"error": "Черновик не найден"}
    if action.status != "proposed":
        return {"error": f"Черновик уже {action.status} — подготовьте изменение заново"}
    now = datetime.now(timezone.utc)
    if action.expires_at < now:
        action.status = "expired"
        await db.commit()
        return {"error": "Черновик устарел (15 минут) — подготовьте изменение заново"}
    if not can_edit(user):
        return {"error": "Нет права assistant_mcp: изменение"}
    p = action.payload
    if reason := _allowed(p["path"], p["method"]):
        return {"error": reason}
    action.status, action.confirmed_at = "executing", now
    await db.commit()
    try:
        res = await call_api(user, p["method"], p["path"], p.get("query"), p.get("body"))
    except Exception as exc:  # noqa: BLE001 — сохраняем причину в черновике и отдаём её модели
        action.status, action.error = "failed", repr(exc)[:500]
        await db.commit()
        return {"error": "Платформа не выполнила действие", "detail": repr(exc)[:300]}
    action.status = "executed" if res["ok"] else "failed"
    action.executed_at = datetime.now(timezone.utc)
    action.result_ref = {"status": res["status"]}
    if not res["ok"]:
        action.error = to_text(res["data"])[:1000]
    await db.commit()
    return {"done": res["ok"], "status": res["status"], "result": res["data"]}


def guide() -> str:
    from app.services.assistant.platform_help import HELP
    from app.services.assistant.platform_map import PAGES, PROCESSES

    help_text = "\n".join(f"- {h['text']}" for h in HELP)
    return (
        "# TeenTechEd — как устроена платформа\n\n" + PROCESSES + "\n" + PAGES +
        "\n## Где что в интерфейсе\n" + help_text +
        "\n\n## Как работать через инструменты\n"
        "- Вопросы-подсчёты (сколько, у кого, по странам, доли) — query_metric: правила те же, что у фильтров "
        "общей базы. Человек или объект — find, потом get_record. Тексты (конспекты, база знаний, Telegram) — "
        "search_text, переписка ученика — telegram.\n"
        "- Всё остальное, что есть в платформе, — platform_api_catalog (разделы и действия с полями) и "
        "platform_api_read (любой список или карточка, как на экране, с правами пользователя).\n"
        "- Изменить что-то: platform_api_catalog → platform_prepare_change (черновик и текущее состояние) → "
        "показать пользователю → его явное «да» → platform_confirm_change. Без согласия не подтверждать.\n"
        "- Ответ 403 — у пользователя нет такого права в платформе; 404 — нет записи или нет доступа к ней; "
        "422 — неверные поля (в ответе сказано какие).\n"
    )
