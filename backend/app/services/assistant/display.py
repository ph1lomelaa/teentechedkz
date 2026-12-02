"""Оформление ответа на сервере: таблицы, числа, ссылки, «данные неполные».

Модель пишет только вывод в 1–3 предложения; цифры и таблицы добавляет код,
поэтому дешёвая модель не может их «забыть» или исказить. Строится из
НЕпсевдонимизированных строк — человек видит настоящие имена.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

EMPTY = "не указано"

# Подписи значений перечислений для людей.
VALUE_LABELS: dict[str, str] = {
    "active_work": "в работе", "on_visa": "на визе", "paused": "пауза", "completed_admitted": "поступил",
    "changed_mind": "передумал", "lost_applicant": "отказался", "refund": "возврат", "unpaid": "не оплачено",
    "transferred_pipeline": "перевод", "ielts_retake": "пересдача IELTS", "reapplication": "повторная подача",
    "problem": "проблемный", "suspended": "приостановлен", "no_status": "без статуса",
    "undergraduate": "бакалавриат", "masters": "магистратура", "foundation": "foundation",
    "found_ug": "foundation + бакалавриат", "fall": "осень", "spring": "весна",
    "client_payment": "оплата клиента", "mentor_payout": "выплата ментору", "english_payment": "английский",
    "client_refund": "возврат клиенту", "kaspi": "Kaspi", "bank": "банк", "cash": "наличные", "other": "другое",
    "paid": "оплачен", "pending": "ожидает", "to_be_paid": "к оплате", "cancelled": "отменено",
    "open": "открыта", "awaiting_signature": "ждёт подписи", "in_progress": "в работе", "submitted": "сдана",
    "needs_revision": "на доработке", "accepted": "принята", "blocked_by_agreement": "ждёт соглашения",
    "overdue": "просрочена", "done": "готово", "planned": "запланирована", "none": "без проверки",
    "approved": "одобрено", "returned": "возвращена", "applicant": "ученику", "coordinator": "ментору",
    "scheduled": "запланирована", "completed": "проведена", "draft": "черновик", "rejected": "отклонено",
    "not_started": "не начата", "documents_prep": "готовим документы", "offer_received": "оффер",
    "enrolled": "зачислен", "applied": "подана", "received": "получена", "refused": "отказ",
    "new": "новое", "answered": "отвечено", "closed": "закрыто", "lead": "ведущий", "mzk": "МЗК",
    "main": "основной", "english": "английский", "portfolio": "портфолио", "proforientation": "профориентация",
    "ielts_fee": "сбор IELTS", "intro": "знакомство", "regular": "регулярная", "documents": "документы",
    "roadmap": "роадмап", "application": "подача", "finance": "финансы", "ielts_lesson": "урок IELTS",
    "ielts_mock": "пробный IELTS",
}


def fmt_number(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, Decimal, float)):
        num = float(value)
        if num.is_integer():
            return f"{int(num):,}".replace(",", " ")
        return f"{num:,.2f}".replace(",", " ").replace(".", ",")
    return str(value)


def fmt_value(value: Any) -> str:
    if value is None or value == "":
        return EMPTY
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, (int, float, Decimal)):
        return fmt_number(value)
    if isinstance(value, datetime):
        return value.strftime("%d.%m.%Y %H:%M")
    if isinstance(value, date):
        return value.strftime("%d.%m.%Y")
    text = str(value)
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        try:
            if len(text) == 10:
                return date.fromisoformat(text).strftime("%d.%m.%Y")
            return datetime.fromisoformat(text).strftime("%d.%m.%Y %H:%M")
        except ValueError:
            pass
    return VALUE_LABELS.get(text, text)


def money(value: Any, currency: str | None) -> str:
    text = fmt_number(value)
    return f"{text} {currency}" if currency and value is not None else text


def cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip() or "—"


def table(headers: list[str], rows: Iterable[list[Any]], *, right: set[int] | None = None) -> str:
    """Markdown-таблица; right — номера колонок с числами (выравнивание вправо)."""
    right = right or set()
    out = ["| " + " | ".join(cell(h) for h in headers) + " |",
           "|" + "|".join("---:" if i in right else "---" for i in range(len(headers))) + "|"]
    for r in rows:
        out.append("| " + " | ".join(cell(v) for v in r) + " |")
    return "\n".join(out)


def student_link(name: Any, student_id: Any) -> str:
    if not name:
        return EMPTY
    if not student_id:
        return str(name)
    text = str(name).replace("[", "\\[").replace("]", "\\]")  # «[ТЕСТ] Имя» не ломает ссылку
    return f"[{text}](/workspace/students/{student_id})"


def truncated_line(shown: int, total: int) -> str:
    return f"⚠️ Показано {fmt_number(shown)} из {fmt_number(total)}. Сузьте период или выгрузите в Excel."


def caption(parts: list[str]) -> str:
    parts = [p for p in parts if p]
    return f"_{'; '.join(parts)}_" if parts else ""


def join_blocks(*blocks: str | None) -> str:
    return "\n\n".join(b for b in blocks if b)


def rows_table(rows: list[dict], columns: list[tuple[str, str]], *, total: int | None = None,
               link_student: bool = True) -> str:
    """Таблица из строк инструмента: columns — [(ключ, заголовок)]."""
    body = []
    for r in rows:
        line = []
        for key, _title in columns:
            value = r.get(key)
            if key == "student" and link_student:
                line.append(student_link(value, r.get("student_id")))
            elif key == "link" and value:
                line.append(f"[открыть]({value})")
            elif key.endswith("year") and isinstance(value, int):
                line.append(str(value))  # «2027», а не «2 027»
            else:
                line.append(fmt_value(value))
        body.append(line)
    numeric = {i for i, (key, _) in enumerate(columns)
               if rows and all(isinstance(r.get(key), (int, float, Decimal)) and not isinstance(r.get(key), bool)
                               for r in rows if r.get(key) is not None)
               and any(r.get(key) is not None for r in rows)}
    out = table([t for _, t in columns], body, right=numeric)
    if total is not None and total > len(rows):
        out += "\n\n" + truncated_line(len(rows), total)
    return out


def restored_table(restore, rows: list[dict], columns: list[tuple[str, str]], total: int | None = None) -> str:
    """Таблица из строк инструмента (в псевдонимах): метки → настоящие имена через restore."""
    if not rows:
        return ""  # пусто — скажет текст ответа, пустая таблица не нужна
    real = [{k: (restore(v) if isinstance(v, str) else v) for k, v in r.items()} for r in rows]
    return rows_table(real, columns, total=total, link_student=False)
