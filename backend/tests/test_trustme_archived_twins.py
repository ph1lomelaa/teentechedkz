"""Архивный дубль с тем же ФИО не мешает привязать договор к активной карточке (№496, 04.12.2026)."""
from app.services.trustme_sync import drop_archived_twins


def test_archived_twin_is_ignored():
    rows = [(1, "Мурат Алинур", "+77010000767", False),
            (2, "Мурат Алинур Даулетулы", "+77010000767", True),
            (3, "Старый Клиент Архивович", "+77010000001", True)]
    kept = [r[0] for r in drop_archived_twins(rows)]
    assert kept == [1, 3]


def test_two_active_namesakes_stay():
    rows = [(1, "Иванова Анна", "", False), (2, "Иванова Анна", "", False)]
    assert [r[0] for r in drop_archived_twins(rows)] == [1, 2]
