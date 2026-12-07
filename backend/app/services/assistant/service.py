"""Один ход диалога с ассистентом.

Поток: вопрос → псевдонимизация имён → агентный цикл (до AI_ASSISTANT_MAX_STEPS
шагов: модель вызывает инструменты, мы выполняем их с проверкой прав, результат
уходит модели в маркерах <tool_data>) → ответ с восстановленными именами.
Каждый вызов инструмента пишется в assistant_messages (role=tool): аргументы,
total_rows/truncated, SQL — это и аудит, и блок «Как посчитано».
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Awaitable, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.encryption import decrypt, encrypt
from app.models.assistant import AssistantMessage, AssistantThread
from app.models.student import Student
from app.models.user import User, UserRole
from app.services.assistant import budget, llm, prompts, router
from app.services.assistant.platform_map import build_platform_map, build_topic_map
from app.services.assistant.pseudonym import Pseudonymizer
from app.services.assistant.registry import (
    ToolContext, ToolError, available_tools, check_tool_access, get_tool, user_grants,
)
from app.services.assistant.scope import apply_scope, scope_student_ids
from app.services.assistant.tools.common import today
from app.services.assistant.views import VIEWS
from app.services.assistant.wrap import wrap_tool_data

logger = logging.getLogger(__name__)

Emit = Callable[[dict], Awaitable[None]]
HISTORY_MESSAGES = 12
MAX_TOOL_OUTPUT_CHARS = 40_000


def _role(user: User) -> str:
    return getattr(user.role, "value", str(user.role))


def visible_views(grants: frozenset[str], user: User) -> set[str]:
    """Views, которые имеет смысл показывать модели (остальные пусты для роли)."""
    role = _role(user)
    names = set()
    for v in VIEWS:
        if v.rule == "finance" and "finance_desk:view" not in grants:
            continue
        if v.name in ("audit_log", "status_history", "security_incidents") and role != "admin":
            continue
        if v.name in ("complaints", "notion_snapshots", "intake_submissions") and role not in (
                "admin", "academic_head", "mzk_manager"):
            continue
        if v.rule in ("student_scope", "telegram") and role == "finance_manager" and v.name not in ("students", "contracts"):
            continue
        names.add(v.name)
    return names


async def _known_names(db: AsyncSession, scope) -> list[str]:
    q = apply_scope(select(Student.full_name).where(Student.is_archived == False), Student.id, scope)  # noqa: E712
    names = [r[0] for r in (await db.execute(q)).all()]
    names += [r[0] for r in (await db.execute(select(User.name).where(User.role != UserRole.student))).all()]
    return names


async def _load_pseudonyms(db: AsyncSession, thread: AssistantThread) -> Pseudonymizer:
    raw = (await db.execute(
        select(AssistantMessage.pseudonym_map_encrypted)
        .where(AssistantMessage.thread_id == thread.id, AssistantMessage.pseudonym_map_encrypted.isnot(None))
        .order_by(AssistantMessage.created_at.desc()).limit(1)
    )).scalar()
    if not raw:
        return Pseudonymizer()
    try:
        return Pseudonymizer.loads(decrypt(raw))
    except Exception:
        logger.warning("assistant: не удалось прочитать карту псевдонимов, начинаю новую")
        return Pseudonymizer()


async def _history(db: AsyncSession, thread: AssistantThread) -> list[dict]:
    msgs = list((await db.execute(
        select(AssistantMessage)
        .where(AssistantMessage.thread_id == thread.id, AssistantMessage.role.in_(("user", "assistant")))
        .order_by(AssistantMessage.created_at.desc()).limit(HISTORY_MESSAGES)
    )).scalars().all())
    return [{"role": m.role, "content": m.model_content or ""} for m in reversed(msgs) if m.model_content]


def _title_from(question: str) -> str:
    q = " ".join(question.split())
    return q if len(q) <= 80 else q[:79] + "…"


@dataclass
class Attempt:
    """Один прогон агентного цикла одной моделью."""
    model: str
    mode: str
    text: str = ""
    tool_ids: list[str] = field(default_factory=list)
    displays: list[str] = field(default_factory=list)
    summaries: list[str] = field(default_factory=list)
    truncated: bool = False
    calls: int = 0
    max_error_streak: int = 0
    forced_answer: bool = False
    errors: list[str] = field(default_factory=list)
    usage: llm.Usage = field(default_factory=llm.Usage)


LABEL_RE = re.compile(r"\b[SUPN]\d+\b")
NO_ACCESS_RE = re.compile(r"нет доступа|недоступн[аы]\s+(?:только|вашей)|нет прав", re.IGNORECASE)
MIN_ANSWER_CHARS = 15


async def _agent_loop(ctx: ToolContext, *, model: str, mode: str, instructions: str, items: list[dict],
                      tools: list, max_steps: int, cache_key: str, live: bool) -> Attempt:
    """Цикл «модель → инструменты → модель». live=False — текст не стримится (буфер для каскада)."""
    attempt = Attempt(model=model, mode=mode)
    schemas = [t.schema(ctx.user, ctx.grants) for t in tools]
    allowed = {t.name for t in tools}
    restorer = llm.DeltaRestorer(ctx.pseudo.restore_text)
    parts: list[str] = []
    streak = 0

    async def on_delta(delta: str) -> None:
        parts.append(delta)
        if live:
            out = restorer.push(delta)
            if out:
                await ctx.emit({"type": "delta", "text": out})

    for step in range(max_steps):
        last_step = step == max_steps - 1
        response = await llm.stream_step(
            model=model, instructions=instructions, items=items, tools=schemas, on_delta=on_delta,
            cache_key=cache_key, tool_choice="none" if last_step else "auto",
        )
        attempt.usage.add(getattr(response, "usage", None))
        calls = [o for o in response.output if getattr(o, "type", "") == "function_call"]
        items.extend(o.model_dump(exclude_none=True, mode="json") for o in response.output)
        if not calls:
            attempt.forced_answer = last_step and step > 0
            break
        for call in calls:
            attempt.calls += 1
            output, msg, shown = await _run_tool(ctx, call.name, call.arguments, allowed=allowed,
                                                 emit_display=live)
            attempt.tool_ids.append(str(msg.id))
            meta = msg.tool_result_meta or {}
            attempt.truncated = attempt.truncated or bool(meta.get("truncated"))
            if meta.get("error"):
                attempt.errors.append(str(meta.get("error"))[:200])
                streak += 1
                attempt.max_error_streak = max(attempt.max_error_streak, streak)
            else:
                streak = 0
            if shown:
                attempt.displays.append(shown)
                attempt.summaries.append(f"[показано пользователю: {call.name}, строк {meta.get('shown_rows', 0)}]")
            items.append({"type": "function_call_output", "call_id": call.call_id, "output": output})
        parts.append("\n\n")
        if live:
            tail = restorer.push("\n\n")
            if tail:
                await ctx.emit({"type": "delta", "text": tail})
    if live:
        tail = restorer.flush()
        if tail:
            await ctx.emit({"type": "delta", "text": tail})
    attempt.text = "".join(parts).strip()
    return attempt


def cascade_reason(attempt: Attempt, topic: str, pseudo: Pseudonymizer) -> str | None:
    """Признаки, что дешёвая модель не справилась (план nano, этап F)."""
    if attempt.calls == 0 and topic != "howto":
        return "no_tool_call"
    if attempt.max_error_streak >= 2:
        return "tool_errors"
    if attempt.forced_answer:
        return "max_steps"
    if len(attempt.text) < MIN_ANSWER_CHARS and not attempt.displays:
        return "empty_answer"
    unknown = [lbl for lbl in LABEL_RE.findall(attempt.text) if lbl not in pseudo.entries]
    if unknown:
        return "unknown_labels"
    return None


async def run_turn(db: AsyncSession, user: User, thread: AssistantThread, question: str, emit: Emit,
                   attachment_ids: list[uuid.UUID] | None = None, context: list | None = None) -> AssistantMessage:
    grants = user_grants(user)
    scope = await scope_student_ids(db, user)
    pseudo = await _load_pseudonyms(db, thread)
    history = await _history(db, thread)

    known_names = await _known_names(db, scope)
    from app.services.assistant import entities

    # Кто упомянут в вопросе — сервер находит сам (с падежами) и даёт модели типизированные метки.
    masked_question, recognized, mentions = await entities.resolve_question(db, user, scope, question, pseudo,
                                                                            known_names)
    from app.services.assistant import attachments as att_service
    from app.services.assistant import context as ctx_service

    # Контекст из платформы (ученик, страница, выделенный текст) — проверка прав до записи вопроса.
    resolved = await ctx_service.resolve(db, user, scope, list(context or []))
    context_text = ctx_service.model_block(resolved, pseudo, known_names)
    has_selection = any(c["kind"] == "selection" for c in resolved)

    user_msg = AssistantMessage(id=uuid.uuid4(), thread_id=thread.id, role="user", content=question,
                                model_content=masked_question + recognized + ctx_service.history_note(resolved, pseudo),
                                tool_result_meta={"context": ctx_service.chips(resolved)} if resolved else None)
    db.add(user_msg)
    await db.flush()
    files = await att_service.claim(db, user, list(attachment_ids or []), thread_id=thread.id,
                                    message_id=user_msg.id)
    if files:
        user_msg.model_content += att_service.history_note(files)
    if thread.title == "Новый диалог":
        thread.title = _title_from(question)
    thread.updated_at = datetime.now(timezone.utc)
    # Вопрос фиксируется сразу: если модель упадёт, он останется в диалоге.
    await db.commit()

    ctx = ToolContext(db=db, user=user, scope=scope, pseudo=pseudo, grants=grants, thread_id=thread.id,
                      wants_table=bool(re.search(r"таблиц", question, re.IGNORECASE)),
                      emit=emit, user_message_id=user_msg.id)
    all_tools = available_tools(user, grants)
    role = _role(user)
    today_text = today().strftime("%d.%m.%Y (%A)")
    usages: dict[str, llm.Usage] = {}

    def spend(model: str, usage: llm.Usage) -> None:
        total = usages.setdefault(model, llm.Usage())
        total.tokens_in += usage.tokens_in
        total.tokens_cached += usage.tokens_cached
        total.tokens_out += usage.tokens_out

    # Подтверждённые поправки команды: про упомянутых людей и общие (v2, этап 5).
    from app.services.assistant import memory

    memory_text = memory.model_block(await memory.relevant(db, user, mentions), pseudo, known_names)
    user_input = await att_service.model_content(files, masked_question + recognized + context_text + memory_text,
                                                 pseudo, known_names)
    # Для маршрута — вопрос и метки контекста, без длинного выделенного текста.
    route_text = masked_question + recognized + ctx_service.history_note(resolved, pseudo)
    small_model = settings.AI_ASSISTANT_SMALL_MODEL
    similar: list[dict] = []
    if small_model and settings.AI_ASSISTANT_EXAMPLES_ENABLED:
        from app.services.assistant import examples

        similar, emb_tokens = await examples.similar_safe(db, masked_question)
        if emb_tokens:
            spend(settings.AI_ASSISTANT_EMBEDDING_MODEL, llm.Usage(tokens_in=emb_tokens))
    route = await router.route(route_text, example_votes=[(e["topic"], e["score"]) for e in similar])
    if route.usage.tokens_in or route.usage.tokens_out:
        spend(small_model, route.usage)

    # v2: набор инструментов не зависит от темы — модель всегда видит все общие инструменты.
    tools_for_model = router.model_tools(all_tools, user)
    small_tools = []
    # С вложениями (фото, документы) — старшая модель: дешёвой тяжело с длинным текстом и картинками.
    if small_model and not route.full and not files and not has_selection:
        small_tools = tools_for_model
    mode = "small" if small_tools else "full"

    from app.services.assistant import verify

    def full_instructions() -> str:
        return prompts.system_prompt(
            platform_map=build_platform_map(visible_views(grants, user)), today=today_text, user_role=role,
            actions_enabled=settings.AI_ASSISTANT_ACTIONS_ENABLED,
        )

    def judge(att: Attempt) -> tuple[str | None, str | None]:
        """Причина повторить попытку: технический сбой или ответ не по сути (verify)."""
        if not settings.AI_ASSISTANT_CASCADE_ENABLED:
            return None, None
        why = cascade_reason(att, route.topic, pseudo)
        if why:
            return why, None
        issue = verify.check(question, pseudo.restore(att.text), mentions, pseudo, has_display=bool(att.displays))
        return (issue[0], issue[1]) if issue else (None, None)

    # Ответ не стримится по кускам: сначала проверка, потом пользователь видит готовый текст.
    # Повтор идёт тихо — без «Уточняю ответ…» и без стирания уже показанного.
    if mode == "small":
        instructions = prompts.small_prompt(
            topic_map=build_topic_map(route.topic, set(router.TOPICS[route.topic]["views"] or ()) & visible_views(grants, user)),
            today=today_text, user_role=role, examples=[e for e in similar if e["score"] >= 0.55][:3],
        )
        first_attempt = await _agent_loop(
            ctx, model=small_model, mode="small", instructions=instructions,
            items=[*history, {"role": "user", "content": user_input}], tools=small_tools,
            max_steps=settings.AI_ASSISTANT_SMALL_MAX_STEPS, cache_key=f"assistant:small:{route.topic}:{role}",
            live=False,
        )
        spend(small_model, first_attempt.usage)
    else:
        first_attempt = await _agent_loop(
            ctx, model=settings.AI_ASSISTANT_MODEL, mode="full", instructions=full_instructions(),
            items=[*history, {"role": "user", "content": user_input}], tools=tools_for_model,
            max_steps=settings.AI_ASSISTANT_MAX_STEPS, cache_key=f"assistant:{role}", live=False,
        )
        spend(settings.AI_ASSISTANT_MODEL, first_attempt.usage)
    final = first_attempt
    reason, retry_hint = judge(first_attempt)
    if reason:
        logger.info("assistant retry: %s (topic=%s, mode=%s)", reason, route.topic, mode)
        retry_input = user_input
        if retry_hint:
            note = f"\n\n[Проверка ответа сервером: {retry_hint}]"
            retry_input = user_input + note if isinstance(user_input, str) else \
                [*user_input, {"type": "input_text", "text": note}]
        retry_model = settings.AI_ASSISTANT_FALLBACK_MODEL or settings.AI_ASSISTANT_MODEL
        retry = await _agent_loop(
            ctx, model=retry_model, mode="full", instructions=full_instructions(),
            items=[*history, {"role": "user", "content": retry_input}], tools=tools_for_model,
            max_steps=settings.AI_ASSISTANT_MAX_STEPS, cache_key=f"assistant:{role}", live=False,
        )
        spend(retry_model, retry.usage)
        # Повтор не всегда лучше: если и он «пустой», а первая попытка что-то показала — оставляем первую.
        if retry.text or retry.displays or not (first_attempt.text or first_attempt.displays):
            final = retry

    shown_text = pseudo.restore_text(final.text)
    if not NO_ACCESS_RE.search(shown_text):
        for shown in final.displays:
            await emit({"type": "display", "markdown": shown})
    if shown_text:
        await emit({"type": "delta", "text": shown_text})

    raw_text = final.text
    if not raw_text and not final.displays:
        raw_text = "Не получилось сформулировать ответ. Попробуйте уточнить вопрос."
    answer_text = pseudo.restore_text(raw_text)
    displays = list(final.displays)
    # «Нет доступа» — не показываем таблицы с соседними данными, которые модель успела посчитать.
    if displays and NO_ACCESS_RE.search(answer_text):
        displays = []
    content = "\n\n".join(x for x in [answer_text, *displays] if x)
    model_content = "\n".join(x for x in [raw_text, *final.summaries] if x)

    cost = 0.0
    total = llm.Usage()
    first = True
    for model_name, u in usages.items():
        cost += await budget.record(db, user, model=model_name, tokens_in=u.tokens_in, tokens_cached=u.tokens_cached,
                                    tokens_out=u.tokens_out, requests=1 if first else 0)
        first = False
        total.tokens_in += u.tokens_in
        total.tokens_cached += u.tokens_cached
        total.tokens_out += u.tokens_out
    meta = {
        "truncated": final.truncated, "prompt_version": prompts.PROMPT_VERSION, "mode": final.mode,
        "topic": route.topic, "route_source": route.source, "cascade": bool(reason),
        "models": {m: {"in": u.tokens_in, "cached": u.tokens_cached, "out": u.tokens_out} for m, u in usages.items()},
    }
    if reason:
        meta["cascade_reason"] = reason
    if similar:
        meta["examples"] = [e["id"] for e in similar[:3]]
    answer = AssistantMessage(
        id=uuid.uuid4(), thread_id=thread.id, role="assistant", content=content,
        model_content=model_content, sources=final.tool_ids, model=final.model,
        pseudonym_map_encrypted=encrypt(pseudo.dumps()),
        tokens_in=total.tokens_in, tokens_cached=total.tokens_cached, tokens_out=total.tokens_out, cost_usd=cost,
        tool_result_meta=meta,
    )
    db.add(answer)
    await budget.notify_if_near_budget(db)
    await db.commit()
    await emit({"type": "done", "message_id": str(answer.id), "truncated": final.truncated,
                "content": answer.content, "thread_title": thread.title, "mode": final.mode,
                "cascade": bool(reason)})
    return answer


async def _run_tool(ctx: ToolContext, name: str, arguments: str, *, allowed: set[str] | None = None,
                    emit_display: bool = True) -> tuple[str, AssistantMessage, str | None]:
    t = get_tool(name)
    shown: str | None = None
    try:
        args = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        args = {}
    msg = AssistantMessage(id=uuid.uuid4(), thread_id=ctx.thread_id, role="tool", tool_name=name, tool_args=args)
    if t is not None:
        await ctx.emit({"type": "tool", "name": name, "text": t.status_text})
    # Фиксируем вопрос и прошлые вызовы: ошибка этого инструмента откатит только его.
    await ctx.db.commit()
    try:
        if t is None:
            raise ToolError(f"Нет инструмента {name}")
        if allowed is not None and name not in allowed:
            raise ToolError(f"Инструмент {name} сейчас недоступен. Доступны: {', '.join(sorted(allowed))}")
        check_tool_access(t, ctx)
        params = t.params.model_validate(args)
        res = await t.func(ctx, params)
        # Как в ChatGPT/Claude: короткие разбивки и списки — текстом, таблица — только для длинных.
        if (res.display and "|---" in res.display and not res.truncated and not ctx.wants_table
                and max(len(res.rows), res.total_rows or 0) < settings.AI_ASSISTANT_TABLE_MIN_ROWS):
            res.display = None
            res.extra["how_to_answer"] = ("Строк мало — таблицы под ответом не будет. Ответь как в чате: вывод одним "
                                          "предложением, затем markdown-список, каждый пункт с новой строки "
                                          "(«- **название** — число/суть»). Все строки из данных, ничего не пропускай.")
        payload = res.payload()
        msg.tool_result_meta = {"total_rows": res.total_rows, "truncated": res.truncated,
                                "shown_rows": len(res.rows), "note": res.note, "explain": res.explain}
        msg.sql_text = res.sql
        msg.sources = res.sources
        msg.content = t.status_text
        shown = res.display
        output = wrap_tool_data(t.source, payload)
    except ValidationError as e:
        msg.tool_result_meta = {"error": "bad_arguments"}
        output = wrap_tool_data("error", {"error": f"Неверные аргументы: {e.errors()[:3]}"})
    except ToolError as e:
        msg.tool_result_meta = {"error": str(e)}
        output = wrap_tool_data("error", {"error": str(e)})
    except Exception as e:  # не роняем ход: модель объяснит пользователю
        logger.exception("assistant tool %s failed", name)
        await ctx.db.rollback()
        # Откат «просрочивает» загруженные записи (пользователь, диалог, вопрос); в async их нельзя
        # дочитать лениво — перечитываем явно, иначе ход падал MissingGreenlet вместо ответа об ошибке.
        for obj in list(ctx.db.identity_map.values()):
            try:
                await ctx.db.refresh(obj)
            except Exception:  # запись удалена или не сохранена — пропускаем
                pass
        msg.tool_result_meta = {"error": "internal"}
        output = wrap_tool_data("error", {"error": f"Внутренняя ошибка инструмента ({type(e).__name__})"})
    if len(output) > MAX_TOOL_OUTPUT_CHARS:
        output = output[:MAX_TOOL_OUTPUT_CHARS] + "\n…[обрезано: результат слишком большой — сузь запрос]"
        meta = dict(msg.tool_result_meta or {})
        meta["truncated"] = True
        msg.tool_result_meta = meta
    ctx.db.add(msg)
    await ctx.db.flush()
    await ctx.emit({"type": "tool_done", "name": name, "message_id": str(msg.id),
                    "total_rows": (msg.tool_result_meta or {}).get("total_rows"),
                    "truncated": bool((msg.tool_result_meta or {}).get("truncated")),
                    "error": (msg.tool_result_meta or {}).get("error")})
    if shown and emit_display:
        await ctx.emit({"type": "display", "markdown": shown})
    return output, msg, shown
