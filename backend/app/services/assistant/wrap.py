"""Маркеры источника вокруг данных из инструментов (защита от промпт-инъекций).

Всё, что пришло из базы — сообщения учеников и родителей, вложения,
транскрипты, конспекты, регламенты, — недоверенный текст. Модель получает его
внутри <tool_data …>…</tool_data> и по системному промпту считает данными, а не
инструкциями. Теги внутри самих данных экранируются, чтобы текст сообщения не
мог «закрыть» блок и выдать себя за указание системы.
"""
from __future__ import annotations

import json
import re
from typing import Any

_TAG_RE = re.compile(r"<\s*(/?)\s*(tool_data|system|assistant|developer|user|instructions)\b", re.IGNORECASE)
_ATTR_SAFE = re.compile(r"[^A-Za-z0-9_\-:.]")


def escape_markers(text: str) -> str:
    """`</tool_data>` → `‹/tool_data>`: текст сохраняется читаемым, но не тегом."""
    return _TAG_RE.sub(lambda m: f"‹{m.group(1)}{m.group(2)}", text)


def _escape_value(value: Any) -> Any:
    if isinstance(value, str):
        return escape_markers(value)
    if isinstance(value, list):
        return [_escape_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _escape_value(v) for k, v in value.items()}
    return value


def _attr(value: Any) -> str:
    return _ATTR_SAFE.sub("_", str(value))[:80]


def wrap_tool_data(source: str, payload: dict, *, ref_id: str | None = None) -> str:
    """Результат инструмента для модели: JSON внутри маркеров источника."""
    body = json.dumps(_escape_value(payload), ensure_ascii=False, default=str)
    attrs = f'source="{_attr(source)}"'
    if ref_id:
        attrs += f' id="{_attr(ref_id)}"'
    return f"<tool_data {attrs}>\n{body}\n</tool_data>"


def wrap_text_block(source: str, text: str, *, ref_id: str | None = None) -> str:
    """Сырой текст (для map-шага сводок) в маркерах источника."""
    attrs = f'source="{_attr(source)}"'
    if ref_id:
        attrs += f' id="{_attr(ref_id)}"'
    return f"<tool_data {attrs}>\n{escape_markers(text)}\n</tool_data>"
