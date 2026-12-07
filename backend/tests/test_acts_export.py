"""«Договоры и акты» в экспорте общей базы: столбцы, цвета, дополнительные листы — тем же serialize_rows."""
from datetime import datetime, timezone
from io import BytesIO

from openpyxl import load_workbook

from app.services.acts_export import acts_sheets, closure, enrich_rows
from app.services.student_export import ACTS_PRESET, expand_columns, serialize_rows

COLUMNS = [{"key": "ielts", "label": "Подготовка IELTS"}, {"key": "portfolio", "label": "Портфолио"}]
SENT_AT = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)


def trow(sid, status, cells, total, closed, contracts=True):
    return {"student_id": sid, "full_name": sid, "status": status, "intake": 2027, "mzk": {"name": "Динара"},
            "contracts": [{"number": "Д-1"}] if contracts else [], "services_total": total, "services_closed": closed,
            "percent": round(100 * closed / total) if total else None, "cells": cells}


def act(sid, sent=True, state="Готов", current=True):
    return {"student_id": sid, "act_id": "1", "file_name": f"Акт-{sid}.pdf", "act_date": "2026-11-19",
            "period_start": None, "period_end": None, "contract_number": "Д-1", "contract_date": "2026-01-10",
            "contract_total": 100, "currency": "KZT", "services": "Подготовка IELTS", "services_count": 1,
            "amount": None, "state": state, "is_current": current, "supersedes": "", "created_by": "Инара",
            "created_at": SENT_AT, "mail_status": "Отправлен" if sent else "Не отправлялся",
            "mail_recipient": "m@x.kz" if sent else "", "mail_at": SENT_AT if sent else None, "mail_by": "Инара",
            "mail_attempts": int(sent), "sent_count": int(sent)}


TABLE = {"columns": COLUMNS, "rows": [
    trow("А", "active_work", {"ielts": {"state": "sent", "date": "2026-11-20"}, "portfolio": {"state": "missing"}}, 2, 1),
    trow("Б", "on_visa", {"ielts": {"state": "ready", "date": "2026-11-21"}, "portfolio": {"state": "none"}}, 1, 1),
    trow("В", None, {}, 0, 0, contracts=False)]}
ACTS = [act("А"), act("Б", sent=False), act("Б", sent=False, state="Черновик", current=False)]


def test_enrich_and_file_in_general_export_style(monkeypatch):
    from app.services import student_export

    monkeypatch.setattr(student_export, "service_columns",
                        lambda: {"act:ielts": "Акт: Подготовка IELTS", "act:portfolio": "Акт: Портфолио"})
    rows = [{"student_id": s, "full_name": s, "effective_status": "active_work", "degree_level": "undergraduate"}
            for s in ("А", "Б", "В")]
    enrich_rows(rows, TABLE, ACTS)
    a, b, v = rows
    assert a["acts_closure"] == "Частично" and a["act:ielts"] == "Отправлен 20.11.2026" and a["act:portfolio"] == "Не создан"
    assert a["acts_last_sent"] == "20.11.2026 14:00" and a["acts_recipient"] == "m@x.kz" and a["acts_percent"] == "50%"
    assert b["act:ielts"] == "Создан 21.11.2026, не отправлен" and b["acts_drafts"] == "1" and b["acts_sent"] == "0"
    assert v["acts_closure"] == "Нет договора"

    cols = expand_columns(list(ACTS_PRESET) + ["degree_level"])
    content = serialize_rows(rows, cols, "xlsx", extra_sheets=acts_sheets(TABLE, ACTS), parameters={"Строк": "3"})
    wb = load_workbook(BytesIO(content))
    assert wb.sheetnames == ["Студенты", "Все акты", "Акты по статусам", "Акты по услугам", "Параметры"]
    ws = wb["Студенты"]
    head = [c.value for c in ws[1]]
    assert ws[1][0].fill.fgColor.rgb.endswith("EEECE4") and not ws.sheet_view.showGridLines  # как общая база
    line = {h: c for h, c in zip(head, ws[2])}
    assert line["Акт: Подготовка IELTS"].value == "Отправлен 20.11.2026"
    assert line["Акт: Подготовка IELTS"].fill.fgColor.rgb.endswith("DCEFE0")
    assert line["Акт: Портфолио"].fill.fgColor.rgb.endswith("F7D8D7")
    assert line["Уровень"].value == "Бакалавр"
    stat = {r[0]: r for r in wb["Акты по статусам"].iter_rows(values_only=True)}
    assert stat["Итого"][1] == 3 and stat["Активная работа"][3] == 1
    assert len(list(wb["Все акты"].iter_rows())) == 1 + 3


def test_closure():
    assert closure({"contracts": [], "services_total": 0}) == "Нет договора"
    assert closure({"contracts": [1], "services_total": 0}) == "Договор без услуг"
    assert closure({"contracts": [1], "services_total": 2, "services_closed": 2}) == "Все услуги закрыты"
