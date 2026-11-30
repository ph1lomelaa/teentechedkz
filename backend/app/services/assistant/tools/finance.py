"""Финансы: договор ученика, платежи за период, долги. Только finance_desk:view."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.permissions import Action
from app.models.contract import Contract
from app.models.finance import PaymentAllocation, PaymentScheduleItem
from app.models.payment import Payment
from app.models.student import Student
from app.services.assistant.registry import ToolContext, ToolResult, tool
from app.services.assistant.scope import apply_scope
from app.services.assistant.tools.common import (
    clamp_limit, period_bounds, resolve_student, result, row, student_ref, today,
)
from app.services.finance_desk import aging_bucket

_FIN = ("finance_desk", Action.view)


class ContractParams(BaseModel):
    student: str = Field(description="Ученик: метка S1, id или имя")


@tool("contract_summary",
      "Деньги по договору ученика: стоимость, оплачено, остаток, график платежей и просрочки.",
      ContractParams, permission=_FIN, source="contract", status_text="Смотрю договор и оплаты…")
async def contract_summary(ctx: ToolContext, p: ContractParams) -> ToolResult:
    s = await resolve_student(ctx, p.student)
    contracts = list((await ctx.db.execute(
        select(Contract).where(Contract.student_id == s.id).order_by(Contract.created_at)
    )).scalars().all())
    out = []
    d = today()
    for c in contracts:
        paid = (await ctx.db.execute(
            select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.contract_id == c.id, Payment.type == "client_payment", Payment.status == "paid")
        )).scalar() or Decimal(0)
        items = (await ctx.db.execute(
            select(PaymentScheduleItem.id, PaymentScheduleItem.label, PaymentScheduleItem.kind,
                   PaymentScheduleItem.amount, PaymentScheduleItem.due_date,
                   func.coalesce(func.sum(PaymentAllocation.amount), 0).label("allocated"))
            .outerjoin(PaymentAllocation, PaymentAllocation.schedule_item_id == PaymentScheduleItem.id)
            .where(PaymentScheduleItem.contract_id == c.id, PaymentScheduleItem.cancelled_at.is_(None))
            .group_by(PaymentScheduleItem.id).order_by(PaymentScheduleItem.due_date.nulls_last())
        )).all()
        schedule = [row(label=i.label or i.kind, amount=i.amount, due_date=i.due_date, paid=i.allocated,
                        overdue=bool(i.due_date and i.due_date < d and i.allocated < i.amount) or None)
                    for i in items]
        out.append(row(contract_id=c.id, link=f"/finance/contracts/{c.id}", number=c.number,
                       student=student_ref(ctx, s), pipeline_status=c.pipeline_status, amount=c.amount,
                       currency=c.currency, paid_client=paid,
                       remaining=(c.amount - paid) if c.amount is not None else None,
                       client_remaining_notion=c.client_remaining_amount,
                       remaining_date=c.client_remaining_date if c.remaining_date_set_at else None)
                   | {"schedule": schedule})
    return result(out, len(out), sources=[{"type": "contract", "id": str(c.id)} for c in contracts])


class PaymentsParams(BaseModel):
    date_from: date | None = Field(None, description="По умолчанию — начало текущего месяца")
    date_to: date | None = None
    type: Literal["client_payment", "mentor_payout", "english_payment", "client_refund"] | None = "client_payment"
    group_by: Literal["day", "month", "method", "type"] | None = None
    limit: int = 30


@tool("payments_period",
      "Платежи за период: сумма и количество, с разбивкой (group_by) или список. Считает только оплаченные.",
      PaymentsParams, permission=_FIN, source="payment", status_text="Считаю платежи…")
async def payments_period(ctx: ToolContext, p: PaymentsParams) -> ToolResult:
    d = today()
    start_day = p.date_from or d.replace(day=1)
    start, end = period_bounds(start_day, p.date_to or d)
    base = (select(Payment, Contract.student_id).join(Contract, Contract.id == Payment.contract_id)
            .where(Payment.status == "paid", Payment.paid_at >= start.date(), Payment.paid_at < end.date()))
    if p.type:
        base = base.where(Payment.type == p.type)
    base = apply_scope(base, Contract.student_id, ctx.scope)
    sub = base.subquery()
    totals = (await ctx.db.execute(select(func.count(), func.coalesce(func.sum(sub.c.amount), 0)).select_from(sub))).one()
    note = f"Период {start_day}…{p.date_to or d}; всего {totals[0]} платежей на сумму {float(totals[1]):,.0f}."
    if p.group_by:
        key = {"day": sub.c.paid_at, "month": func.date_trunc("month", sub.c.paid_at),
               "method": sub.c.method, "type": sub.c.type}[p.group_by]
        groups = (await ctx.db.execute(
            select(key.label("key"), func.count().label("count"), func.sum(sub.c.amount).label("sum"))
            .group_by(key).order_by(key)
        )).all()
        rows = [row(**{p.group_by: g.key if g.key is not None else "не указано"}, count=g.count, sum=g.sum)
                for g in groups]
        return result(rows, len(rows), note=note)
    items = (await ctx.db.execute(base.order_by(Payment.paid_at.desc()).limit(clamp_limit(p.limit)))).all()
    names = {s.id: s.full_name for s in (await ctx.db.execute(
        select(Student).where(Student.id.in_({sid for _, sid in items})))).scalars().all()}
    rows = [row(payment_id=pay.id, paid_at=pay.paid_at, amount=pay.amount, currency=pay.currency,
                type=pay.type, method=pay.method, student=student_ref(ctx, student_id=sid, name=names.get(sid)))
            for pay, sid in items]
    return result(rows, totals[0], note=note)


class DebtsParams(BaseModel):
    count_only: bool = False
    limit: int = 30


@tool("debts_overview",
      "Просроченные платежи клиентов по графику: кто, сколько, на сколько дней, корзины 0–30/31–60/60+.",
      DebtsParams, permission=_FIN, source="payment_schedule_item", status_text="Смотрю долги…")
async def debts_overview(ctx: ToolContext, p: DebtsParams) -> ToolResult:
    d = today()
    alloc = (select(PaymentAllocation.schedule_item_id, func.sum(PaymentAllocation.amount).label("paid"))
             .group_by(PaymentAllocation.schedule_item_id).subquery())
    q = (select(PaymentScheduleItem, Student, func.coalesce(alloc.c.paid, 0).label("paid"))
         .join(Student, Student.id == PaymentScheduleItem.student_id)
         .outerjoin(alloc, alloc.c.schedule_item_id == PaymentScheduleItem.id)
         .where(PaymentScheduleItem.cancelled_at.is_(None), PaymentScheduleItem.due_date < d,
                func.coalesce(alloc.c.paid, 0) < PaymentScheduleItem.amount))
    q = apply_scope(q, PaymentScheduleItem.student_id, ctx.scope)
    sub = q.subquery()
    total, owed = (await ctx.db.execute(
        select(func.count(), func.coalesce(func.sum(sub.c.amount - sub.c.paid), 0)).select_from(sub))).one()
    note = f"Просроченных строк графика: {total}, долг всего {float(owed):,.0f}."
    if p.count_only:
        return result([row(overdue_items=total, debt_total=owed)], 1, note=note)
    items = (await ctx.db.execute(q.order_by(PaymentScheduleItem.due_date).limit(clamp_limit(p.limit)))).all()
    rows = [row(student=student_ref(ctx, s), item=i.label or i.kind, due_date=i.due_date,
                debt=i.amount - paid, currency=i.currency, days_overdue=(d - i.due_date).days,
                bucket=aging_bucket((d - i.due_date).days), link=f"/finance/contracts/{i.contract_id}")
            for i, s, paid in items]
    res = result(rows, total, note=note)
    from app.services.assistant.display import restored_table

    res.display = note + "\n\n" + restored_table(
        ctx.pseudo.restore, rows, [("student", "Ученик"), ("item", "Платёж"), ("due_date", "Срок"),
                                   ("debt", "Долг"), ("currency", "Валюта"), ("days_overdue", "Дней"),
                                   ("link", "Договор")], total)
    return res
