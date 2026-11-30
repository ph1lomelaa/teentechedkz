"""Лимиты и расход ассистента.

- запросов в час — по ролям (AI_ASSISTANT_RATE_LIMITS), Redis;
- токенов в день на пользователя (AI_ASSISTANT_DAILY_TOKENS_PER_USER);
- месячный бюджет (AI_ASSISTANT_MONTHLY_BUDGET_USD): на 80% — уведомление
  админам (один раз за месяц), на 100% — стоп для всех, кроме admin.
Стоимость считается по AI_ASSISTANT_PRICES (USD за 1M токенов); без цен —
только токены, бюджет не срабатывает.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import AssistantUsage
from app.models.user import User, UserRole


class LimitExceeded(Exception):
    def __init__(self, message: str, status_code: int = 429):
        super().__init__(message)
        self.status_code = status_code


def role_key(user: User) -> str:
    return getattr(user.role, "value", str(user.role))


def hourly_limit(user: User) -> int:
    limits = settings.AI_ASSISTANT_RATE_LIMITS
    return int(limits.get(role_key(user), limits.get("default", 50)))


def cost_usd(model: str, tokens_in: int, tokens_cached: int, tokens_out: int) -> float:
    price = settings.AI_ASSISTANT_PRICES.get(model)
    if not price:
        return 0.0
    uncached = max(0, tokens_in - tokens_cached)
    return (uncached * price.get("in", 0) + tokens_cached * price.get("cached", price.get("in", 0))
            + tokens_out * price.get("out", 0)) / 1_000_000


def _today():
    return datetime.now(timezone.utc).date()


async def month_cost(db: AsyncSession) -> float:
    start = _today().replace(day=1)
    return float((await db.execute(
        select(func.coalesce(func.sum(AssistantUsage.cost_usd), 0)).where(AssistantUsage.day >= start)
    )).scalar() or 0)


async def check_before_request(db: AsyncSession, user: User) -> None:
    from app.services.rate_limit import _hit

    allowed, retry = await _hit(f"rl:assistant:{user.id}", limit=hourly_limit(user), window_seconds=3600)
    if not allowed:
        raise LimitExceeded(f"Лимит вопросов в час исчерпан, попробуйте через {max(1, retry // 60)} мин.")
    used = (await db.execute(
        select(AssistantUsage.tokens_in + AssistantUsage.tokens_out)
        .where(AssistantUsage.user_id == user.id, AssistantUsage.day == _today())
    )).scalar() or 0
    if used >= settings.AI_ASSISTANT_DAILY_TOKENS_PER_USER:
        raise LimitExceeded("Дневной лимит ассистента исчерпан. Он обновится завтра.")
    budget = settings.AI_ASSISTANT_MONTHLY_BUDGET_USD
    if budget and settings.AI_ASSISTANT_PRICES and user.role != UserRole.admin:
        if await month_cost(db) >= budget:
            raise LimitExceeded("Месячный бюджет ассистента исчерпан. Обратитесь к администратору.", 402)


async def record(db: AsyncSession, user: User, *, model: str, tokens_in: int, tokens_cached: int,
                 tokens_out: int, requests: int = 0) -> float:
    cost = cost_usd(model, tokens_in, tokens_cached, tokens_out)
    stmt = insert(AssistantUsage).values(
        id=uuid.uuid4(), user_id=user.id, day=_today(), requests=requests, tokens_in=tokens_in,
        tokens_cached=tokens_cached, tokens_out=tokens_out, cost_usd=cost,
    ).on_conflict_do_update(
        constraint="uq_assistant_usage_user_day",
        set_={
            "requests": AssistantUsage.requests + requests,
            "tokens_in": AssistantUsage.tokens_in + tokens_in,
            "tokens_cached": AssistantUsage.tokens_cached + tokens_cached,
            "tokens_out": AssistantUsage.tokens_out + tokens_out,
            "cost_usd": AssistantUsage.cost_usd + cost,
        },
    )
    await db.execute(stmt)
    return cost


async def notify_if_near_budget(db: AsyncSession) -> None:
    """80% месячного бюджета — одно уведомление админам за месяц."""
    budget = settings.AI_ASSISTANT_MONTHLY_BUDGET_USD
    if not budget or not settings.AI_ASSISTANT_PRICES:
        return
    spent = await month_cost(db)
    if spent < budget * 0.8:
        return
    from app.models.notification import Notification
    from app.services.rate_limit import _get_redis

    month = _today().strftime("%Y-%m")
    try:
        first = await _get_redis().set(f"assistant:budget80:{month}", "1", nx=True, ex=40 * 86400)
    except Exception:
        first = True
    if not first:
        return
    admins = (await db.execute(select(User.id).where(User.role == UserRole.admin, User.is_active == True))).all()  # noqa: E712
    for (admin_id,) in admins:
        db.add(Notification(
            user_id=admin_id, kind="assistant_budget", priority="high",
            title="ИИ-ассистент: израсходовано 80% месячного бюджета",
            body=f"Потрачено ${spent:.2f} из ${budget:.2f}. При 100% ассистент остановится для всех, кроме админа.",
            link="/workspace/assistant",
        ))
