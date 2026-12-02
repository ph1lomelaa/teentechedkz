"""Инструменты ассистента: импорт модуля регистрирует их в registry.TOOLS."""
from app.services.assistant.tools import core, data, finance, meetings, metrics, misc, students, tasks, telegram  # noqa: F401
