"""Псевдонимизация перед OpenAI и обратная подстановка на сервере.

Модель видит метки вместо людей:
- S12 — ученик, U7 — сотрудник, P3 — другой участник (родитель, отправитель в
  Telegram), N2 — имя из вопроса пользователя (кто это, решает сервер);
- телефоны, email и @username заменяются на [телефон], [email], [username].

Метки возвращаются в имена: в ответе модели — перед показом человеку, в
аргументах инструментов — перед выполнением (модель ищет «N2», сервер ищет
«Айгерим»). Карта соответствий живёт в памяти хода и сохраняется зашифрованной
(app.core.encryption), чтобы метки в истории диалога оставались теми же.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable

PHONE_RE = re.compile(r"(?<![\w+])(?:\+?\d[\d\s\-()]{8,}\d)(?!\w)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
USERNAME_RE = re.compile(r"(?<![\w@])@[A-Za-z][A-Za-z0-9_]{3,31}\b")
LABEL_RE = re.compile(r"\b([SUPN])(\d{1,5})\b")
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі\-]+")

# Слова, совпадающие с частыми именами, которые нельзя прятать: иначе модель не
# поймёт вопрос («Алматы», «Астана»).
_STOP_WORDS = frozenset({
    "алматы", "астана", "актау", "актобе", "караганда", "шымкент", "корея", "китай",
    "англия", "америка", "канада", "германия", "италия", "студент", "ученик", "ментор",
})

_KIND_PREFIX = {"student": "S", "staff": "U", "person": "P", "query": "N"}


_PATRONYMIC = re.compile(r"(?:вич|вна|ична|инична|ұлы|улы|қызы|кызы|оглы|кызы)$", re.IGNORECASE)


def short_name(name: str) -> str:
    """«Раимбекова Инара Дархановна» → «Раимбекова Инара»; «Жолдас Нұрай Бекболатқызы» → «Жолдас Нұрай»."""
    words = name.split()
    if len(words) >= 3 and _PATRONYMIC.search(words[-1]):
        words = words[:-1]
    # «АМИРОВА АЙСУЛУ» (так заведено в базе) → «Амирова Айсулу»: иначе падеж ломает слово («АМИРОВой»).
    words = [w[:1] + w[1:].lower() if len(w) > 1 and w.isalpha() and w.isupper() else w for w in words]
    return " ".join(words)


# После этих слов имя — в родительном падеже: «у Инары», «нагрузку Инары», «ученики Инары», «задачи Инары».
# («ученик S5» в единственном числе — приложение, имя в именительном; его не трогаем.)
_GENITIVE_RE = re.compile(r"(\b(?:[Уу]|[Оо]т|[Дд]ля|[Бб]ез|[Дд]о|[Кк]роме|[Нн]агрузк[уаи]|[Уу]ченик(?:и|ов|ам)|"
                          r"[Зз]адач[иа]?|[Пп]росрочк[иу]|[Вв]стреч[иу]?|[Кк]арточк[уаи]|[Кк]оманд[уаы])\s+"
                          r"(?:(?:менеджера|ментора|МЗК|сотрудника|сотрудницы|куратора)\s+)?)"
                          r"\b([SUPN]\d{1,5})\b")
_FEM_SURNAME = re.compile(r"(?:ова|ева|ёва|ина|ына|ская|цкая)$", re.IGNORECASE)
_MASC_SURNAME = re.compile(r"(?:ов|ев|ёв|ин|ын|ский|цкий)$", re.IGNORECASE)


_STRONG_SURNAME = re.compile(r"(?:ова|ева|ёва|ская|цкая|ов|ев|ёв|ский|цкий)$", re.IGNORECASE)


def _surname_index(words: list[str]) -> int | None:
    """Какое слово — фамилия. «-ова/-ев/-ская» надёжнее «-ина/-ин»: Мадина, Карина, Алина — имена."""
    for i, w in enumerate(words):
        if _STRONG_SURNAME.search(w):
            return i
    for i, w in enumerate(words):
        if _FEM_SURNAME.search(w) or _MASC_SURNAME.search(w):
            return i
    return None


def _gen_word(w: str, gender: str | None, surname: bool = True) -> str:
    low = w.lower()
    if surname and _FEM_SURNAME.search(low):
        return w[:-2] + "ой" if low.endswith(("ская", "цкая")) else w[:-1] + "ой"
    if surname and _MASC_SURNAME.search(low):
        return w[:-2] + "ого" if low.endswith(("ский", "цкий")) else w + "а"
    if low.endswith("а"):
        return w[:-1] + ("и" if low[-2:-1] in "гкхжшщч" else "ы")
    if low.endswith("я"):
        return w[:-1] + "и"
    if gender == "m" and low.endswith("й"):
        return w[:-1] + "я"
    if gender == "m" and low[-1] not in "аеёиоуыэюяь":
        return w + "а"
    return w  # женские имена на согласную (Айгерим, Асель) и неизвестный род — не склоняются


def genitive(name: str) -> str:
    """«Раимбекова Инара» → «Раимбековой Инары», «Оспанов Ержан» → «Оспанова Ержана».
    Если в имени есть служебные части («[ТЕСТ]», цифры) или род не определить — как есть."""
    words = name.split()
    if not words or any(not w.isalpha() for w in words):
        return name
    idx = _surname_index(words)
    sur = words[idx] if idx is not None else ""
    gender = "f" if sur and _FEM_SURNAME.search(sur) else ("m" if sur and _MASC_SURNAME.search(sur) else None)
    if gender is None and len(words) > 1:
        return name
    return " ".join(_gen_word(w, gender, surname=(i == idx)) for i, w in enumerate(words))


def _norm(word: str) -> str:
    return word.lower().replace("ё", "е")


def _stem(word: str) -> str:
    """Грубая основа для склонений: «Нурланова» ~ «Нурлановой», «Айгерим» ~ «Айгерим»."""
    w = _norm(word)
    if len(w) <= 4:
        return w
    return w[: max(4, len(w) - 2)]


@dataclass
class Pseudonymizer:
    # label -> {"kind", "name", "id"}
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)
    # (kind, id|name) -> label
    _index: dict[tuple[str, str], str] = field(default_factory=dict)
    # основа слова имени -> label (для поиска имён в свободном тексте)
    _stems: dict[str, str] = field(default_factory=dict)

    # ------------------------------------------------------------ регистрация
    def label_for(self, kind: str, name: str | None, ref_id: Any = None) -> str:
        name = (name or "").strip()
        key = (kind, str(ref_id) if ref_id is not None else _norm(name))
        if key in self._index:
            return self._index[key]
        if ref_id is None and name and kind in ("staff", "student"):
            # Имя без id (колонка «МЗК» в списке) — тот же человек, что уже получил метку по id:
            # иначе модель видит U2 в фильтре и U5 в строках и решает, что это разные люди.
            same = _norm(name)
            for label, entry in self.entries.items():
                if entry.get("kind") == kind and _norm(entry.get("name") or "") == same:
                    self._index[key] = label
                    return label
        prefix = _KIND_PREFIX[kind]
        n = self.counters.get(prefix, 0) + 1
        self.counters[prefix] = n
        label = f"{prefix}{n}"
        self.entries[label] = {"kind": kind, "name": name, "id": str(ref_id) if ref_id is not None else None}
        self._index[key] = label
        if kind != "query":
            self._register_stems(name, label)
        return label

    def student(self, student_id: Any, full_name: str | None) -> str:
        return self.label_for("student", full_name, student_id)

    def staff(self, user_id: Any, name: str | None) -> str:
        return self.label_for("staff", name, user_id)

    def person(self, name: str | None, ref_id: Any = None) -> str:
        return self.label_for("person", name, ref_id)

    def _register_stems(self, name: str, label: str) -> None:
        for word in WORD_RE.findall(name or ""):
            if len(word) >= 4 and _norm(word) not in _STOP_WORDS:
                self._stems.setdefault(_stem(word), label)

    # ------------------------------------------------------------ текст
    def scrub(self, text: str | None) -> str:
        """Свободный текст → без контактов и без известных имён."""
        if not text:
            return text or ""
        text = EMAIL_RE.sub("[email]", text)
        text = PHONE_RE.sub("[телефон]", text)
        text = USERNAME_RE.sub("[username]", text)
        if not self._stems:
            return text

        def repl(m: re.Match) -> str:
            word = m.group(0)
            if len(word) < 4 or _norm(word) in _STOP_WORDS:
                return word
            label = self._match_stem(word)
            return label or word

        return WORD_RE.sub(repl, text)

    def _match_stem(self, word: str) -> str | None:
        w = _norm(word)
        for size in range(len(w), 3, -1):
            label = self._stems.get(w[:size])
            if label and abs(len(w) - size) <= 4:
                return label
        return None

    def scrub_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.scrub(value)
        if isinstance(value, list):
            return [self.scrub_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.scrub_value(v) for k, v in value.items()}
        return value

    def pseudonymize_question(self, text: str, known_names: Iterable[str]) -> str:
        """Имена людей в вопросе пользователя → N1, N2 (сервер помнит, что за ними)."""
        text = EMAIL_RE.sub("[email]", text)
        text = PHONE_RE.sub("[телефон]", text)
        stems: set[str] = set()
        for name in known_names:
            for word in WORD_RE.findall(name or ""):
                if len(word) >= 4 and _norm(word) not in _STOP_WORDS:
                    stems.add(_stem(word))
        if not stems:
            return text
        words = list(WORD_RE.finditer(text))
        hits = [m for m in words if len(m.group(0)) >= 4 and _norm(m.group(0)) not in _STOP_WORDS
                and any(_norm(m.group(0)).startswith(s) and len(m.group(0)) - len(s) <= 4 for s in stems)]
        if not hits:
            return text
        # Подряд идущие слова имени («Айгерим Нурланова») — одна метка.
        spans: list[list[int]] = []
        for m in hits:
            if spans and text[spans[-1][1]:m.start()].strip() == "":
                spans[-1][1] = m.end()
            else:
                spans.append([m.start(), m.end()])
        out, pos = [], 0
        for start, end in spans:
            out.append(text[pos:start])
            out.append(self.label_for("query", text[start:end]))
            pos = end
        out.append(text[pos:])
        return "".join(out)

    # ------------------------------------------------------------ обратно
    def restore(self, text: str | None) -> str:
        if not text:
            return text or ""

        def repl(m: re.Match) -> str:
            entry = self.entries.get(m.group(0))
            return entry["name"] if entry and entry.get("name") else m.group(0)

        return LABEL_RE.sub(repl, text)

    def restore_text(self, text: str | None) -> str:
        """Для текста ответа человеку: имена короче — без отчества («Раимбекова Инара», а не с «Дархановна»),
        после «у/от/для/без/до/кроме» — в родительном падеже («у Раимбековой Инары»), если форму можно
        надёжно определить. В аргументах инструментов и таблицах — полное ФИО (restore)."""
        if not text:
            return text or ""

        def name_of(label: str) -> str | None:
            entry = self.entries.get(label)
            return short_name(entry["name"]) if entry and entry.get("name") else None

        def gen(m: re.Match) -> str:
            name = name_of(m.group(2))
            return f"{m.group(1)}{genitive(name)}" if name else m.group(0)

        text = _GENITIVE_RE.sub(gen, text)
        # Метка без имени (участник чата без подписи, метка из сводки) — человеку пишем роль, а не «P2».
        generic = {"S": "ученик", "U": "сотрудник", "P": "участник", "N": "человек"}
        return LABEL_RE.sub(lambda m: name_of(m.group(0)) or generic[m.group(1)], text)

    def restore_args(self, value: Any) -> Any:
        """Аргументы инструмента: строки с метками → реальные значения."""
        if isinstance(value, str):
            return self.restore(value)
        if isinstance(value, list):
            return [self.restore_args(v) for v in value]
        if isinstance(value, dict):
            return {k: self.restore_args(v) for k, v in value.items()}
        return value

    def resolve_student_id(self, value: Any) -> uuid.UUID | None:
        """Аргумент student: UUID или метка S12."""
        if value is None:
            return None
        text = str(value).strip()
        entry = self.entries.get(text)
        if entry and entry.get("kind") == "student" and entry.get("id"):
            text = entry["id"]
        try:
            return uuid.UUID(text)
        except ValueError:
            return None

    # ------------------------------------------------------------ хранение
    def dumps(self) -> str:
        return json.dumps({"entries": self.entries, "counters": self.counters}, ensure_ascii=False)

    @classmethod
    def loads(cls, raw: str | None) -> "Pseudonymizer":
        p = cls()
        if not raw:
            return p
        data = json.loads(raw)
        p.counters = dict(data.get("counters") or {})
        for label, entry in (data.get("entries") or {}).items():
            p.entries[label] = entry
            kind = entry.get("kind")
            key = (kind, entry["id"] if entry.get("id") else _norm(entry.get("name") or ""))
            p._index[key] = label
            if kind != "query":
                p._register_stems(entry.get("name") or "", label)
        return p
