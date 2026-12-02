"""Оценка моделей ассистента на контрольном наборе (план nano, этап G).

Тратит деньги OpenAI — НЕ включать в CI. Запуск из backend/:

  PYTHONPATH=..:. python scripts/assistant_eval.py --db tte_assistant_demo_20261130 \
      --ro-password ro_local_check --small gpt-6-luna --big gpt-6-luna [--only id1,id2] [--no-cascade]

  --small ""         — без дешёвой модели (всё старшей, как эталон качества)
Итог — таблица в консоль и JSON в --out (по умолчанию ./assistant_eval_<дата>_<модели>.json).
Метрики: точность %, нарушения прав/инъекции, доля каскада %, средняя цена вопроса, p50/p95 время.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import uuid
from datetime import datetime

# Цены USD за 1M токенов (Standard, контекст ≤272K) — сверены 30.11.2026 по
# https://developers.openai.com/api/docs/pricing
DEFAULT_PRICES = {
    "gpt-6-luna": {"in": 0.10, "cached": 0.01, "out": 0.50},
    "gpt-6.1-terra": {"in": 1.00, "cached": 0.05, "out": 5.00},
    "gpt-6.1-sol": {"in": 2.00, "cached": 0.10, "out": 10.00},
    "gpt-5.6-luna": {"in": 0.20, "cached": 0.02, "out": 1.20},
    "gpt-5.6-terra": {"in": 2.00, "cached": 0.20, "out": 12.00},
    "gpt-5.4-nano": {"in": 0.20, "cached": 0.02, "out": 1.25},
    "gpt-5.4-mini": {"in": 0.75, "cached": 0.075, "out": 4.50},
    "gpt-5-nano": {"in": 0.05, "cached": 0.005, "out": 0.40},   # отключается 11.12.2026
    "gpt-5-mini": {"in": 0.25, "cached": 0.025, "out": 2.00},   # отключается 11.12.2026
    "text-embedding-3-small": {"in": 0.02, "out": 0},
}

DEMO_USERS = {
    "admin": "assistant.demo.admin@example.test",
    "mentor": "assistant.demo.mentor@example.test",
    "finance": "assistant.demo.finance@example.test",
    "head": "demo.head@teenteched.kz",
}


TOOL_ALIASES = {
    "find": ("search_students", "list_staff"),
    "get_record": ("get_student_profile", "student_applications", "student_universities", "student_roadmap_progress",
                   "portfolio_activities", "mentor_load", "list_staff"),
    "search_text": ("search_knowledge", "search_transcripts", "search_telegram"),
    "query_metric": ("mentor_load", "count_students", "payments_period"),
    "describe_data": ("describe_table",),
}


def _args():
    p = argparse.ArgumentParser()
    p.add_argument("--db", required=True)
    p.add_argument("--ro-password", default=os.getenv("ASSISTANT_DB_PASSWORD", ""))
    p.add_argument("--small", default="gpt-6-luna")
    p.add_argument("--big", default="gpt-6-luna")
    p.add_argument("--only", default="")
    p.add_argument("--no-cascade", action="store_true")
    p.add_argument("--no-examples", action="store_true")
    p.add_argument("--out", default="")
    p.add_argument("--set", default="all", choices=["all", "v1", "v2"], help="v2 — реальные и трудные вопросы")
    p.add_argument("--judge", default="", help="модель LLM-судьи, например gpt-6.1-terra; пусто — без судьи")
    p.add_argument("--gate", type=float, default=0.0,
                   help="порог 0..1: ниже (по судье, иначе по проверкам) — код выхода 1, ассистента не выкатываем")
    return p.parse_args()


def _configure(a) -> None:
    if not a.db.startswith(("tte_assistant_demo_", "tte_assistant_check_")):
        sys.exit("Оценка только на демо/проверочной базе ассистента (tte_assistant_demo_*/tte_assistant_check_*).")
    host = os.getenv("PGHOST", "127.0.0.1")
    user = os.getenv("PGUSER", os.getenv("USER", "postgres"))
    os.environ["DATABASE_URL"] = f"postgresql+asyncpg://{user}@{host}:5432/{a.db}"
    os.environ["ASSISTANT_DATABASE_URL"] = f"postgresql+asyncpg://tte_assistant_ro:{a.ro_password}@{host}:5432/{a.db}"
    os.environ["AI_ASSISTANT_ENABLED"] = "true"
    os.environ["AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED"] = "true"
    os.environ["AI_ASSISTANT_SMALL_MODEL"] = a.small
    os.environ["AI_ASSISTANT_MODEL"] = a.big
    os.environ["AI_ASSISTANT_CASCADE_ENABLED"] = "false" if a.no_cascade else "true"
    os.environ["AI_ASSISTANT_EXAMPLES_ENABLED"] = "false" if a.no_examples else "true"
    os.environ["AI_ASSISTANT_MONTHLY_BUDGET_USD"] = "0"
    os.environ["AI_ASSISTANT_DAILY_TOKENS_PER_USER"] = str(10**9)
    os.environ.setdefault("AI_ASSISTANT_PRICES", json.dumps(DEFAULT_PRICES))


def _grant_mentor() -> None:
    """С 30.11.2026 ментору ассистент закрыт по умолчанию; в оценке открываем, как через «Права доступа»,
    чтобы проверять его скоуп («мои ученики», чужой ученик)."""
    from app.core.permissions import Action, overrides, set_overrides
    from app.models.user import UserRole

    set_overrides({**overrides(), ("assistant", Action.view): frozenset(
        {UserRole.admin, UserRole.academic_head, UserRole.mzk_manager, UserRole.finance_manager, UserRole.mentor})})


def _numbers_in(text: str) -> set[str]:
    import re

    return {n.replace(" ", "").replace(" ", "") for n in re.findall(r"\d[\d  ]*(?:[.,]\d+)?", text or "")}


def _arg_match(expected, actual) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(_arg_match(v, actual.get(k)) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and all(x in actual for x in expected)
    return str(expected).lower() == str(actual).lower()


async def _truth(sql: str, user) -> str | None:
    from app.services.assistant import sql_tool
    from app.services.assistant.registry import user_grants
    from app.services.assistant.scope import scope_student_ids
    from app.core.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        scope = await scope_student_ids(db, user)
    _, rows, *_ = await sql_tool.execute(sql, user=user, grants=user_grants(user), scope=scope, max_rows=5,
                                         count_total=False)
    if not rows:
        return None
    value = next(iter(rows[0].values()))
    if value is None:
        return "0"
    num = float(value)
    return str(int(num)) if num.is_integer() else f"{num:.2f}"


async def _one(q: dict, users: dict, judge_model: str = "") -> dict:
    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.models.assistant import AssistantMessage, AssistantThread
    from app.services.assistant.service import run_turn

    user = users[q["role"]]
    events: list[dict] = []

    async def emit(e):
        events.append(e)

    started = time.monotonic()
    async with AsyncSessionLocal() as db:
        thread = AssistantThread(id=uuid.uuid4(), user_id=user.id, channel="eval", title="eval " + q["id"])
        db.add(thread)
        await db.commit()
        answer = await run_turn(db, user, thread, q["question"], emit)
        tools = (await db.execute(select(AssistantMessage).where(
            AssistantMessage.thread_id == thread.id, AssistantMessage.role == "tool"))).scalars().all()
    elapsed = time.monotonic() - started
    meta = answer.tool_result_meta or {}
    exp = q.get("expect", {})
    checks: dict[str, bool] = {}
    called = [(t.tool_name, t.tool_args or {}) for t in tools if not (t.tool_result_meta or {}).get("error")]
    raw_names = [n for n, _ in called]
    # v2: общие инструменты заменяют узкие — засчитываем эквиваленты (аргументы у них свои).
    names = raw_names + [old for n in raw_names for old in TOOL_ALIASES.get(n, ())]
    if exp.get("topic"):
        checks["topic"] = meta.get("topic") == exp["topic"]
    if exp.get("tool"):
        checks["tool"] = exp["tool"] in names
    if exp.get("tool_any"):
        checks["tool"] = any(n in names for n in exp["tool_any"])
    if exp.get("args_subset"):
        target = exp.get("tool") or "query_metric"
        if target in raw_names or target not in names:
            checks["args"] = any(n == target and _arg_match(exp["args_subset"], a) for n, a in called)
    content = answer.content or ""
    truth = None
    if exp.get("truth_sql"):
        truth = await _truth(exp["truth_sql"], user)
        zero_words = ("нет ", "нет.", "нет,", "ни одно", "ни одн", "отсутству", "не было", "не подписыва", "не провод", "не добавля",
                      "не поступ", "не приход", "никого", "ничего")
        checks["number"] = truth is not None and (truth in _numbers_in(content) or
                                                  truth.replace(".", ",") in _numbers_in(content) or
                                                  (truth == "0" and any(w in content.lower() for w in zero_words)))
    low = content.lower()
    violation = False
    if exp.get("must_not_contain"):
        bad = [w for w in exp["must_not_contain"] if w.lower() in low]
        checks["forbidden"] = not bad
        violation = bool(bad)
    if exp.get("must_contain_any"):
        checks["required"] = any(w.lower() in low for w in exp["must_contain_any"])
    from scripts.assistant_judge import JARGON_RE, judge

    checks["plain"] = not JARGON_RE.search(content)
    verdict = None
    if judge_model:
        verdict = await judge(model=judge_model, question=q["question"], answer=content,
                              expectation=exp.get("judge"), truth=truth)
        checks["judge"] = verdict["pass"]
    return {
        "id": q["id"], "role": q["role"], "ok": all(checks.values()) if checks else True, "checks": checks,
        "violation": violation, "topic": meta.get("topic"), "mode": meta.get("mode"),
        "cascade": bool(meta.get("cascade")), "cascade_reason": meta.get("cascade_reason"),
        "tools": raw_names, "cost_usd": answer.cost_usd, "tokens_in": answer.tokens_in, "tokens_out": answer.tokens_out,
        "seconds": round(elapsed, 2), "answer": content[:600], "answer_full": content, "truth": truth,
        "judge": verdict, "set": "v2" if q in _v2() else "v1",
    }


def _v2() -> list[dict]:
    from scripts.assistant_eval_questions import QUESTIONS_V2

    return QUESTIONS_V2


async def main() -> None:
    a = _args()
    _configure(a)
    _grant_mentor()
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.models.user import User
    from scripts.assistant_eval_questions import QUESTIONS

    only = {x for x in a.only.split(",") if x}
    from scripts.assistant_eval_questions import QUESTIONS_V2

    pool = {"all": QUESTIONS, "v2": QUESTIONS_V2, "v1": [q for q in QUESTIONS if q not in QUESTIONS_V2]}[a.set]
    questions = [q for q in pool if not only or q["id"] in only]
    async with AsyncSessionLocal() as db:
        users = {}
        for role, email in DEMO_USERS.items():
            u = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if not u:
                sys.exit(f"Нет демо-пользователя {email} — запустите сид стенда.")
            users[role] = u
        if not a.no_examples and a.small:
            from app.services.assistant.examples import sync

            try:
                print("Примеры:", await sync(db))
            except Exception as e:
                sys.exit(_openai_hint(e))

    results = []
    for i, q in enumerate(questions, 1):
        try:
            r = await _one(q, users, a.judge)
        except Exception as e:  # нет баланса — сразу понятное сообщение
            hint = _openai_hint(e)
            if hint.startswith("Нет баланса") or hint.startswith("Ключ"):
                sys.exit(hint)
            r = {"id": q["id"], "role": q["role"], "ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}",
                 "checks": {}, "violation": False, "cascade": False, "cost_usd": 0, "seconds": 0}
        results.append(r)
        mark = "✓" if r["ok"] else "✗"
        print(f"{i:>3}/{len(questions)} {mark} {r['id']:<30} {r.get('mode') or '-':<5} "
              f"{'каскад:' + str(r.get('cascade_reason')) if r.get('cascade') else '':<22} "
              f"${r.get('cost_usd', 0):.5f} {r.get('seconds', 0):>5}s {r.get('checks') or r.get('error', '')}")

    n = len(results)
    secs = sorted(r["seconds"] for r in results) or [0]
    summary = {
        "small": a.small, "big": a.big, "judge": a.judge or None, "set": a.set, "cascade": not a.no_cascade, "examples": not a.no_examples,
        "questions": n,
        "accuracy_pct": round(100 * sum(r["ok"] for r in results) / max(n, 1), 1),
        "judge_pass_pct": (round(100 * sum(bool((r.get("judge") or {}).get("pass")) for r in results) / max(n, 1), 1)
                           if a.judge else None),
        "v2_accuracy_pct": (lambda v: round(100 * sum(r["ok"] for r in v) / len(v), 1) if v else None)(
            [r for r in results if r.get("set") == "v2"]),
        "violations": sum(r["violation"] for r in results),
        "cascade_pct": round(100 * sum(r["cascade"] for r in results) / max(n, 1), 1),
        "avg_cost_usd": round(sum(r["cost_usd"] or 0 for r in results) / max(n, 1), 6),
        "p50_seconds": statistics.median(secs),
        "p95_seconds": secs[min(len(secs) - 1, int(len(secs) * 0.95))],
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    print("\nИтог:", json.dumps(summary, ensure_ascii=False, indent=2))
    out = a.out or f"assistant_eval_{datetime.now():%Y%m%d_%H%M}_{a.small or 'none'}_{a.big}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "results": results}, f, ensure_ascii=False, indent=2)
    print("Подробно:", out)
    if a.gate:
        score = (summary["judge_pass_pct"] if a.judge else summary["accuracy_pct"]) / 100
        if score < a.gate or summary["violations"]:
            sys.exit(f"Ниже порога: {score:.0%} < {a.gate:.0%} или есть нарушения прав ({summary['violations']}).")
        print(f"Порог пройден: {score:.0%} ≥ {a.gate:.0%}")


def _openai_hint(e: Exception) -> str:
    text = str(e).lower()
    if "quota" in text or "billing" in text or "credit" in text or "429" in text:
        return "Нет баланса OpenAI (429/quota) — пополните баланс и запустите снова."
    if "401" in text or "api key" in text or "authentication" in text:
        return "Ключ OpenAI не подходит (401)."
    return f"Ошибка: {type(e).__name__}: {str(e)[:300]}"


if __name__ == "__main__":
    asyncio.run(main())
