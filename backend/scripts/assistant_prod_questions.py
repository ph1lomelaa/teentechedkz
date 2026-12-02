"""Еженедельный отчёт по реальным вопросам ассистенту (v2, этап 6). Данные не покидают сервер.

Запуск на сервере:
  docker compose -f docker-compose.prod.yml exec -T backend python scripts/assistant_prod_questions.py --days 7

Что показывает: сколько вопросов и от каких ролей; 👎 с поправками; повторные попытки и их причины
(проверка ответа сервером); ответы «не нашёл/не удалось»; цену. Кандидатов в тест (--candidates) печатает
вопросами без имён учеников — их можно перенести в scripts/assistant_eval_questions.py.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAIL_RE = re.compile(r"не\s+наш[её]л|не\s+найден|не\s+удалось|нет\s+доступа|не\s+могу", re.IGNORECASE)


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--candidates", action="store_true", help="напечатать вопросы-кандидаты в тест")
    a = p.parse_args()

    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.models.assistant import AssistantMemory, AssistantMessage, AssistantThread
    from app.models.user import User

    since = datetime.now(timezone.utc) - timedelta(days=a.days)
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(AssistantMessage, User.role)
            .join(AssistantThread, AssistantThread.id == AssistantMessage.thread_id)
            .join(User, User.id == AssistantThread.user_id)
            .where(AssistantMessage.created_at >= since, AssistantThread.channel != "eval",
                   AssistantMessage.role.in_(("user", "assistant")))
            .order_by(AssistantMessage.thread_id, AssistantMessage.created_at)
        )).all()
        pending = (await db.execute(select(AssistantMemory).where(AssistantMemory.status == "proposed"))).scalars().all()

    pairs, last_q = [], {}
    for msg, role in rows:
        if msg.role == "user":
            last_q[msg.thread_id] = (msg, role)
        elif msg.thread_id in last_q:
            q, r = last_q.pop(msg.thread_id)
            pairs.append((q, msg, getattr(r, "value", r)))

    n = len(pairs)
    roles = Counter(r for *_, r in pairs)
    bad = [(q, ans) for q, ans, _ in pairs if (ans.feedback or {}).get("good") is False]
    good = sum(1 for _, ans, _ in pairs if (ans.feedback or {}).get("good") is True)
    retries = Counter((ans.tool_result_meta or {}).get("cascade_reason") for _, ans, _ in pairs
                      if (ans.tool_result_meta or {}).get("cascade"))
    fails = [(q, ans) for q, ans, _ in pairs if FAIL_RE.search(ans.content or "")]
    cost = sum(ans.cost_usd or 0 for _, ans, _ in pairs)

    print(f"# Ассистент: вопросы за {a.days} дн. (с {since:%d.%m.%Y})\n")
    print(f"- Вопросов: {n}; по ролям: " + ", ".join(f"{k} {v}" for k, v in roles.most_common()))
    print(f"- Оценки: 👍 {good}, 👎 {len(bad)}; поправок ждут проверки: {len(pending)}")
    print(f"- Повторные попытки: {sum(retries.values())} — " + ", ".join(f"{k}: {v}" for k, v in retries.items()))
    print(f"- Ответы «не нашёл / не удалось / нет доступа»: {len(fails)}")
    print(f"- Стоимость: ${cost:.4f} (≈ ${cost / max(n, 1):.5f} за вопрос)\n")
    if bad or fails:
        print("## Что посмотреть")
        for q, ans in (bad + fails)[:30]:
            fb = (ans.feedback or {}).get("comment")
            print(f"- «{(q.content or '')[:160]}» → {(ans.content or '')[:160]!r}" + (f" | поправка: {fb}" if fb else ""))
    if a.candidates:
        print("\n## Кандидаты в тест (вопросы с метками вместо имён)")
        for q, _, role in pairs:
            print(f"- [{role}] {(q.model_content or q.content or '').splitlines()[0][:200]}")


if __name__ == "__main__":
    asyncio.run(main())
