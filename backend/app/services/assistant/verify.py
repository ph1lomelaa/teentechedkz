"""Проверка ответа по смыслу перед показом (этап 4 плана «ассистент v2»).

Технические сбои (нет вызова, ошибки подряд) ловит service.cascade_reason. Здесь — ответы, которые
формально успешны, но плохи: «не нашёл», хотя сервер распознал человека; служебный жаргон;
вопрос «сколько» без числа. Возвращает причину и подсказку для повторной попытки.
"""
from __future__ import annotations

import re

JARGON_RE = re.compile(r"\bметк[аиуеой]\w*|\b[NSUP]\d{1,3}\b|\bSQL\b|\bget_record\b|\bquery_metric\b|\bfind\(",
                       re.IGNORECASE)
NOT_FOUND_RE = re.compile(r"не\s+наш[её]л|не\s+найден|не\s+удалось\s+найти|нет\s+в\s+платформе|"
                          r"не\s+могу\s+(?:определить|найти)", re.IGNORECASE)
COUNT_Q_RE = re.compile(r"\bсколько\b", re.IGNORECASE)
# Ноль словами: «нет», «ни одного», «не было», «не подписывали», «никого»…
ZERO_RE = re.compile(r"\bнет\b|\bни\s+одн|\bотсутству|\bне\s+было|\bне\s+\w+(?:ли|ло|ла|л)\b|\bникого|\bничего",
                     re.IGNORECASE)


def check(question: str, answer: str, mentions: list, pseudo, *, has_display: bool) -> tuple[str, str] | None:
    """(причина, подсказка модели) или None. answer — уже с восстановленными именами."""
    text = answer or ""
    unique = [m.unique for m in mentions if not m.is_self and m.unique]
    if unique and NOT_FOUND_RE.search(text):
        # Модели — только метки, без имён.
        who = "; ".join(f"{pseudo.staff(c.id, c.name) if c.kind == 'staff' else pseudo.student(c.id, c.name)} — "
                        f"{c.subtitle}" for c in unique)
        return ("not_found_but_recognized",
                f"Ответ говорит «не найдено», но сервер нашёл в базе: {who}. "
                "Используй get_record с меткой или query_metric с фильтром по ней.")
    for m in mentions:
        kinds = {c.kind for c in getattr(m, "candidates", [])}
        if not m.is_self and kinds == {"student", "staff"}:
            says_staff = re.search(r"ментор|сотрудни|менеджер|куратор", text, re.IGNORECASE)
            says_student = re.search(r"ученик|ученица|студент", text, re.IGNORECASE)
            if not (says_staff and says_student):
                who = "; ".join(f"{pseudo.staff(c.id, c.name) if c.kind == 'staff' else pseudo.student(c.id, c.name)}"
                                f" — {c.subtitle}" for c in m.candidates[:6])
                return ("mixed_kinds", f"Под имя подходят и ученики, и сотрудники: {who}. Назови обоих (кто есть "
                                       "кто), если вопрос не уточняет, о ком речь.")
    if JARGON_RE.search(text):
        return ("jargon", "В ответе служебные слова (метка, N1, SQL, названия инструментов). Перепиши для "
                          "сотрудника: людей называй метками S/U — сервер подставит имена, слово «метка» не пиши.")
    if COUNT_Q_RE.search(question or "") and not has_display and not re.search(r"\d", text) and not ZERO_RE.search(text):
        if not re.search(r"уточн|какого|какую|кого именно|о ком", text, re.IGNORECASE):
            return ("no_number", "Вопрос «сколько» — в ответе нужно число (посчитай через query_metric).")
    return None
