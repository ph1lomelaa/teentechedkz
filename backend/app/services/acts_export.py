"""Договоры и акты в экспорте общей базы.

Столбцы актов (student_export.ACTS_COLUMNS) добавляются к строкам того же экспорта, что в общей базе, и файл
собирает тот же student_export.serialize_rows — вид один. Дополнительные листы: «Все акты» (строка на акт:
договор, услуги, сумма, черновик/готов/заменён, кому и когда отправлен), «Акты по статусам», «Акты по услугам».
Правило «закрыта ли услуга» — services/act_coverage.py, как в таблице /acts.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Almaty")
STATUS_LABELS = {
    "completed_admitted": "Работа окончена — Поступил", "changed_mind": "Работа окончена — Передумал",
    "lost_applicant": "Пропал абитуриент", "unpaid": "Не оплачено", "refund": "На возврате", "paused": "Пауза",
    "active_work": "Активная работа", "on_visa": "На визе", "problem": "Проблема", "suspended": "Подвешено",
    "ielts_retake": "Пересдача IELTS", "reapplication": "Переподача",
    "transferred_pipeline": "Перевели на другой продукт", "no_status": "Нет статуса",
}
STATUS_ORDER = list(STATUS_LABELS)
STATE_TEXT = {"sent": "Отправлен", "ready": "Создан, не отправлен", "missing": "Не создан", "none": ""}
MAIL_LABELS = {"sent": "Отправлен", "confirmed_sent": "Отправлен (подтверждено вручную)", "failed": "Ошибка отправки",
               "sending": "Отправляется", "unknown": "Неизвестно — проверить"}
SENT = ("sent", "confirmed_sent")


def _date(value) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(TZ).strftime("%d.%m.%Y %H:%M")
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def cell_text(cell: dict) -> str:
    state = cell.get("state", "none")
    if state == "sent" and cell.get("date"):
        return f"Отправлен {_date(cell['date'])}"
    if state == "ready" and cell.get("date"):
        return f"Создан {_date(cell['date'])}, не отправлен"
    return STATE_TEXT.get(state, "")


def status_label(value: str | None) -> str:
    return STATUS_LABELS.get(value or "no_status", value or "Нет статуса")


def closure(row: dict) -> str:
    """Насколько ученик закрыт актами — одной фразой."""
    if not row.get("contracts"):
        return "Нет договора"
    total, closed = row.get("services_total") or 0, row.get("services_closed") or 0
    if not total:
        return "Договор без услуг"
    if closed == total:
        return "Все услуги закрыты"
    return "Частично" if closed else "Ни одного акта"


# ---------------------------------------------------------------- чтение
async def load_table(db, current_user) -> dict:
    """Данные таблицы «Договоры и акты» (GET /acts/table). Ментор — только свои ученики."""
    from sqlalchemy import select

    from app.models.contract import Contract
    from app.models.mentor_assignment import MentorAssignment
    from app.models.student import Student
    from app.models.user import User, UserRole
    from app.services.act_coverage import SERVICE_COLUMNS, SERVICE_LABELS, coverage
    from app.services.student_work_status import load_work_statuses

    stmt = select(Student).where(Student.is_archived.is_(False))
    if current_user.role == UserRole.mentor:
        stmt = stmt.where(Student.id.in_(select(MentorAssignment.student_id).where(
            MentorAssignment.mentor_id == current_user.id, MentorAssignment.is_active.is_(True),
            MentorAssignment.assignment_status == "active")))
    students = (await db.execute(stmt.order_by(Student.full_name, Student.id))).scalars().all()
    ids = [s.id for s in students]
    covered = await coverage(db, ids)
    statuses = await load_work_statuses(db, ids)
    people = defaultdict(list)
    for sid, mentor_id, name, role in (await db.execute(
            select(MentorAssignment.student_id, MentorAssignment.mentor_id, User.name, MentorAssignment.role)
            .join(User, User.id == MentorAssignment.mentor_id).where(
                MentorAssignment.student_id.in_(ids), MentorAssignment.is_active.is_(True),
                MentorAssignment.assignment_status == "active"))).all():
        people[sid].append({"id": str(mentor_id), "name": name, "role": getattr(role, "value", role)})
    mzk = {}
    for sid, user_id, name in (await db.execute(select(Contract.student_id, Contract.mzk_manager_id, User.name)
            .join(User, User.id == Contract.mzk_manager_id).where(Contract.student_id.in_(ids))
            .order_by(Contract.created_at))).all():
        mzk[sid] = {"id": str(user_id), "name": name}
    me = str(current_user.id)
    return {"columns": [{"key": c, "label": SERVICE_LABELS[c]} for c in SERVICE_COLUMNS], "rows": [{
        "student_id": str(s.id), "full_name": s.full_name, "phone": s.phone,
        "status": statuses.get(s.id, {}).get("pipeline_status"),
        "intake": s.intake_year, "degree": getattr(s.degree_level, "value", s.degree_level),
        "responsibles": people[s.id], "mzk": mzk.get(s.id),
        "mine": any(p["id"] == me for p in people[s.id]) or (mzk.get(s.id) or {}).get("id") == me,
        **covered[s.id]} for s in students]}


async def load_base_rows(db, student_ids) -> dict[str, dict]:
    """Строки экспорта общей базы по ученикам — тем же make_rows, что «Экспорт» в общей базе."""
    from sqlalchemy import select

    from app.models.application import Application
    from app.models.contract import Contract
    from app.models.mentor_assignment import MentorAssignment
    from app.models.notion_snapshot import NotionSnapshot
    from app.models.student import Student
    from app.models.telegram_chat import TelegramChat
    from app.models.telegram_chat_session import TelegramChatSession
    from app.models.user import User
    from app.services.student_export import make_rows

    ids = set(student_ids)
    if not ids:
        return {}
    students = (await db.execute(select(Student).where(Student.id.in_(ids)).order_by(Student.full_name))).scalars().all()
    rows = make_rows(
        students, (await db.execute(select(Contract))).scalars().all(),
        (await db.execute(select(NotionSnapshot))).scalars().all(), (await db.execute(select(User))).scalars().all(),
        (await db.execute(select(MentorAssignment))).scalars().all(),
        (await db.execute(select(TelegramChatSession, TelegramChat).join(
            TelegramChat, TelegramChatSession.chat_id == TelegramChat.id))).all(),
        "all", applications=(await db.execute(select(Application))).scalars().all())
    return {r["student_id"]: r for r in rows if r.get("student_id")}


async def load_acts(db, student_ids) -> list[dict]:
    """Все акты учеников (черновики, готовые, заменённые) с историей отправки — плоскими словарями."""
    from sqlalchemy import select

    from app.models.service_act import ActMailAttempt, ServiceAct
    from app.models.trustme_contract import TrustMeContractLink
    from app.models.user import User

    ids = list(student_ids)
    if not ids:
        return []
    acts = (await db.execute(select(ServiceAct).where(ServiceAct.student_id.in_(ids))
                             .order_by(ServiceAct.created_at))).scalars().all()
    act_ids = [a.id for a in acts]
    attempts = defaultdict(list)
    if act_ids:
        for at in (await db.execute(select(ActMailAttempt).where(ActMailAttempt.act_id.in_(act_ids))
                                    .order_by(ActMailAttempt.created_at))).scalars():
            attempts[at.act_id].append(at)
    links = {l.id: l for l in (await db.execute(select(TrustMeContractLink).where(
        TrustMeContractLink.student_id.in_(ids)))).scalars()}
    names = dict((await db.execute(select(User.id, User.name))).all())
    replaced_by = {a.supersedes_id: a for a in acts if a.supersedes_id}
    files = {a.id: a.file_name for a in acts}
    out = []
    for a in acts:
        snap = a.snapshot or {}
        lines = snap.get("lines") or []
        amount = 0.0
        for line in lines:
            try:
                amount += float(line.get("quantity") or 0) * float(line.get("unit_price") or 0)
            except (TypeError, ValueError):
                pass
        tries = attempts.get(a.id, [])
        sent = [t for t in tries if t.status in SENT]
        last = (sent or tries or [None])[-1]
        link = links.get(a.contract_link_id)
        state = ("Черновик" if a.status == "draft" else
                 f"Заменён новой версией ({_date(replaced_by[a.id].created_at)})" if a.id in replaced_by else "Готов")
        out.append({
            "student_id": str(a.student_id), "act_id": str(a.id), "file_name": a.file_name or "",
            "act_date": snap.get("act_date"), "period_start": snap.get("period_start"), "period_end": snap.get("period_end"),
            "contract_number": snap.get("contract_number") or (link.number if link else "") or "",
            "contract_date": snap.get("contract_date"), "contract_total": snap.get("contract_total"),
            "currency": snap.get("currency") or "", "include_amount": bool(snap.get("include_amount")),
            "services": "; ".join(str(l.get("name") or "") for l in lines if l.get("name")),
            # Сумма — только если она есть в акте; иначе пусто, а не «0».
            "services_count": len(lines), "amount": round(amount, 2) if amount else None,
            "state": state, "is_ready": a.status == "ready", "is_current": a.status == "ready" and a.id not in replaced_by,
            "supersedes": files.get(a.supersedes_id, "") if a.supersedes_id else "",
            "created_by": names.get(a.created_by, ""), "created_at": a.created_at,
            "customer_name": snap.get("customer_name") or "", "customer_email": snap.get("customer_email") or "",
            "mail_status": MAIL_LABELS.get(last.status, last.status) if last else "Не отправлялся",
            "mail_recipient": last.recipient if last else "", "mail_at": (last.finished_at or last.created_at) if last else None,
            "mail_by": names.get(last.sent_by, "") if last else "", "mail_attempts": len(tries),
            "sent_count": len(sent), "first_sent_at": sent[0].created_at if sent else None,
        })
    return out


# ---------------------------------------------------------------- поля и листы
def act_fields(row: dict, acts: list[dict]) -> dict[str, str]:
    """Столбцы актов для строки экспорта: row — строка таблицы /acts, acts — акты ученика из load_acts."""
    current = [a for a in acts if a["is_current"]]
    sent = [a for a in acts if a["sent_count"]]
    last_act = max(current, key=lambda a: str(a.get("act_date") or ""), default=None)
    last_sent = max(sent, key=lambda a: a["mail_at"] or datetime.min.replace(tzinfo=TZ), default=None)
    out = {
        "acts_closure": closure(row),
        "acts_contract": ", ".join(str(c.get("number") or c.get("name") or "без номера")
                                   for c in row.get("contracts") or []) or "Нет договора",
        "acts_services_total": str(row.get("services_total") or 0),
        "acts_services_closed": str(row.get("services_closed") or 0),
        "acts_percent": "" if row.get("percent") is None else f"{row['percent']}%",
        "acts_ready": str(len(current)),
        "acts_drafts": str(sum(a["state"] == "Черновик" for a in acts)),
        "acts_sent": str(sum(1 for a in current if a["sent_count"])),
        "acts_last_date": _date(last_act["act_date"]) if last_act else "",
        "acts_last_sent": _date(last_sent["mail_at"]) if last_sent else "",
        "acts_recipient": last_sent["mail_recipient"] if last_sent else "",
    }
    for key, cell in (row.get("cells") or {}).items():
        out[f"act:{key}"] = cell_text(cell)
    return out


def enrich_rows(rows: list[dict], table: dict, acts: list[dict]) -> list[dict]:
    """Добавить к строкам экспорта общей базы столбцы актов (ученики без строки таблицы — пусто)."""
    by_student = {r["student_id"]: r for r in table.get("rows") or []}
    acts_by = defaultdict(list)
    for a in acts:
        acts_by[a["student_id"]].append(a)
    for row in rows:
        source = by_student.get(row.get("student_id"))
        if source is not None:
            row.update(act_fields(source, acts_by.get(row["student_id"], [])))
    return rows


def acts_sheets(table: dict, acts: list[dict], student_ids: set[str] | None = None) -> list[tuple[str, list[str], list[list]]]:
    """Дополнительные листы: «Все акты», «Акты по статусам», «Акты по услугам»."""
    rows = [r for r in table.get("rows") or [] if student_ids is None or r["student_id"] in student_ids]
    rows.sort(key=lambda r: (STATUS_ORDER.index(r.get("status")) if r.get("status") in STATUS_ORDER else 99,
                             (r.get("full_name") or "").lower()))
    by_id = {r["student_id"]: r for r in rows}
    order = {r["student_id"]: i for i, r in enumerate(rows)}
    mine = [a for a in acts if a["student_id"] in by_id]
    all_acts = [[by_id[a["student_id"]].get("full_name"), status_label(by_id[a["student_id"]].get("status")),
                 by_id[a["student_id"]].get("intake"), (by_id[a["student_id"]].get("mzk") or {}).get("name") or "",
                 a["file_name"], _date(a["act_date"]), _date(a["period_start"]), _date(a["period_end"]),
                 a["contract_number"], _date(a["contract_date"]), a["contract_total"], a["services"],
                 a["services_count"], a["amount"], a["currency"], a["state"], a["supersedes"], a["created_by"],
                 _date(a["created_at"]), a["mail_status"], a["mail_recipient"], _date(a["mail_at"]), a["mail_by"],
                 a["mail_attempts"], f"https://teenteched.kz/students/{a['student_id']}"]
                for a in sorted(mine, key=lambda a: (order[a["student_id"]], str(a.get("act_date") or "")))]
    sheets = [("Все акты", ["Студент", "Текущий статус", "Год набора", "МЗК", "Акт (файл)", "Дата акта", "Период с",
                             "Период по", "Договор №", "Дата договора", "Сумма договора", "Услуги в акте", "Пунктов",
                             "Сумма акта", "Валюта", "Состояние акта", "Заменяет акт", "Создал", "Создан",
                             "Отправка", "Кому", "Когда", "Кто отправил", "Попыток отправки", "Карточка"], all_acts)]

    kinds = ["Все услуги закрыты", "Частично", "Ни одного акта", "Договор без услуг", "Нет договора"]
    acts_by = defaultdict(list)
    for a in mine:
        acts_by[a["student_id"]].append(a)
    stats: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        c = stats[status_label(r.get("status"))]
        c["n"] += 1
        c[closure(r)] += 1
        c["total"] += r.get("services_total") or 0
        c["closed"] += r.get("services_closed") or 0
        for a in acts_by[r["student_id"]]:
            c["acts"] += a["is_current"]
            c["sent"] += bool(a["is_current"] and a["sent_count"])
    total = Counter()
    status_rows = []
    for name in [status_label(s) for s in STATUS_ORDER] + sorted(set(stats) - {status_label(s) for s in STATUS_ORDER}):
        if name in stats:
            total.update(stats[name])
            status_rows.append((name, stats[name]))
    status_rows.append(("Итого", total))
    sheets.append(("Акты по статусам", ["Статус", "Учеников", *kinds, "Услуг в договорах", "Закрыто актами",
                                        "% закрыто", "Актов (актуальных)", "Из них отправлено"],
                   [[name, c["n"], *[c[k] for k in kinds], c["total"], c["closed"],
                     f"{round(100 * c['closed'] / c['total'])}%" if c["total"] else "", c["acts"], c["sent"]]
                    for name, c in status_rows]))
    service_rows = []
    for col in table.get("columns") or []:
        st = Counter(((r.get("cells") or {}).get(col["key"]) or {}).get("state") for r in rows)
        n = st["sent"] + st["ready"] + st["missing"]
        if n:
            service_rows.append([col["label"], n, st["sent"], st["ready"], st["missing"],
                                 f"{round(100 * (st['sent'] + st['ready']) / n)}%"])
    sheets.append(("Акты по услугам", ["Услуга", "В договорах", "Акт отправлен", "Создан, не отправлен",
                                       "Акт не создан", "% закрыто"], service_rows))
    return sheets


async def acts_data(db, current_user, student_ids) -> tuple[dict, list[dict]]:
    """Таблица /acts (с правами пользователя) и акты нужных учеников."""
    import uuid as _uuid

    table = await load_table(db, current_user)
    wanted = {str(i) for i in student_ids}
    table["rows"] = [r for r in table["rows"] if r["student_id"] in wanted]
    return table, await load_acts(db, [_uuid.UUID(r["student_id"]) for r in table["rows"]])
