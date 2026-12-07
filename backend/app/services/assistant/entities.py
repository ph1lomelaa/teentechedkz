"""Слой сущностей: кто и что упомянуто в вопросе — до модели (этап 1 плана «ассистент v2»).

Сервер сам находит учеников (в скоупе пользователя) и сотрудников по имени с учётом
падежей («у Инары», «Раимбековой», «с Оспановым») и казахских букв («Нұрай» = «Нурай»).
Модель получает не безликую метку N1, а типизированную: «U3 — сотрудник, ментор»,
«S5 — ученик, поступление 2027». Если имя подходит нескольким — список вариантов,
модель уточняет или отвечает по каждому.

Склонения считаются от ИМЕНИ (формы слов ФИО), а не от вопроса: так «Инара» и
«Инары» совпадают, а случайные слова вопроса не превращаются в людей.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.student import Student
from app.models.user import User, UserRole
from app.services.assistant.scope import apply_scope

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі]+")
_KAZ = str.maketrans("әғқңөұүһіё", "агкноууhие")

# Слова из имён, которые не считаются упоминанием человека (роли, служебные приставки демо/тест-данных).
_GENERIC = frozenset({
    "ментор", "менеджер", "админ", "администратор", "финансист", "руководитель", "академический", "мзк",
    "тест", "демо", "фин", "студент", "ученик", "сотрудник", "команда", "клиент", "родитель",
    "алматы", "астана", "корея", "китай", "италия", "германия", "англия", "америка", "канада",
})
# «я», «мои ученики» — сам пользователь.
_SELF = frozenset({"я", "меня", "мой", "моя", "мои", "моих", "моим", "моими", "моё", "мое"})

ROLE_RU = {
    "admin": "администратор", "academic_head": "академический руководитель", "mzk_manager": "менеджер МЗК",
    "mentor": "ментор", "finance_manager": "финансист",
}
SPECIALTY_RU = {
    "lead": "ведущий", "ielts": "IELTS", "sat": "SAT", "portfolio": "портфолио", "visa": "визы",
    "english": "английский", "career": "профориентация", "country": "страновой", "mzk": "МЗК",
}


def norm(word: str) -> str:
    return word.lower().translate(_KAZ)


def name_forms(word: str) -> set[str]:
    """Падежные формы слова имени/фамилии/отчества (рус. и каз. имена, мужские и женские)."""
    w = norm(word)
    forms = {w}
    if len(w) < 3:
        return forms
    if w.endswith("а"):
        forms |= {w[:-1] + e for e in ("ы", "и", "е", "у", "ой", "ою", "ей")}
    elif w.endswith("я"):
        forms |= {w[:-1] + e for e in ("и", "е", "ю", "ей", "ею")}
    elif w.endswith("й"):
        forms |= {w[:-1] + e for e in ("я", "ю", "ем", "е", "и")}
    elif w.endswith("ь"):
        forms |= {w[:-1] + e for e in ("я", "ю", "ем", "е", "и", "ю")}
    elif w[-1] not in "аеёиоуыэюя":
        forms |= {w + e for e in ("а", "у", "ом", "е", "ым", "ем", "ой")}
    return forms


@dataclass
class Candidate:
    kind: str  # student | staff
    id: uuid.UUID
    name: str
    subtitle: str
    words: frozenset[str]  # нормализованные значимые слова имени


@dataclass
class Mention:
    """Упоминание в вопросе: фрагмент текста и подходящие сущности (1 — однозначно)."""
    text: str
    start: int
    end: int
    candidates: list[Candidate] = field(default_factory=list)
    is_self: bool = False

    @property
    def unique(self) -> Candidate | None:
        return self.candidates[0] if len(self.candidates) == 1 else None


class Index:
    """Индекс форм слов имён → кандидаты. Строится на ход (ученики в скоупе + активные сотрудники)."""

    def __init__(self, candidates: Iterable[Candidate]):
        self.candidates = list(candidates)
        self.forms: dict[str, list[Candidate]] = {}
        for c in self.candidates:
            for w in c.words:
                for f in name_forms(w):
                    self.forms.setdefault(f, []).append(c)

    def lookup(self, word: str) -> list[Candidate]:
        return self.forms.get(norm(word), [])

    def match(self, text: str, kinds: set[str] | None = None) -> list[Candidate]:
        """Все кандидаты, у которых каждое значимое слово запроса есть в имени (с падежами); лучшие — первыми."""
        words = [w for w in WORD_RE.findall(text or "") if len(w) >= 3 and norm(w) not in _GENERIC]
        if not words:
            return []
        sets = [{id(c): c for c in self.lookup(w) if not kinds or c.kind in kinds} for w in words]
        common = set(sets[0]).intersection(*sets[1:]) if sets else set()
        found = [sets[0][k] for k in common]
        if not found:
            # Не все слова совпали: берём тех, у кого совпало больше всего слов (не меньше одного).
            score: dict[int, tuple[int, Candidate]] = {}
            for s in sets:
                for k, c in s.items():
                    score[k] = (score.get(k, (0, c))[0] + 1, c)
            if not score:
                return []
            best = max(n for n, _ in score.values())
            found = [c for n, c in score.values() if n == best]
        return sorted(found, key=lambda c: (c.kind != "staff", c.name))


_F_RE = re.compile(r"(?:вна|ична|қызы|кызы|ова|ева|ёва|ина|ская|цкая)$", re.IGNORECASE)
_M_RE = re.compile(r"(?:вич|ұлы|улы|оглы|ов|ев|ёв|ин|ский|цкий)$", re.IGNORECASE)


def gender_of(name: str | None) -> str | None:
    """«ж»/«м» по отчеству или фамилии — чтобы модель не писала «у него» про Инару. Иначе None."""
    words = [w for w in WORD_RE.findall(name or "") if len(w) >= 3]
    for w in reversed(words):  # отчество надёжнее фамилии
        if _F_RE.search(w):
            return "ж"
        if _M_RE.search(w):
            return "м"
    return None


def _with_gender(text: str, name: str | None) -> str:
    g = gender_of(name)
    return f"{text}, {'женщина' if g == 'ж' else 'мужчина'}" if g else text


def _student_subtitle(s: Student) -> str:
    parts = ["ученица" if gender_of(s.full_name) == "ж" else "ученик"]
    if s.intake_year:
        parts.append(f"поступление {s.intake_year}")
    if s.is_archived:
        parts.append("в архиве")
    return ", ".join(parts)


def staff_subtitle(u: User) -> str:
    role = getattr(u.role, "value", u.role)
    text = f"сотрудник, {ROLE_RU.get(role, role)}"
    spec = [SPECIALTY_RU.get(s, s) for s in (u.mentor_specialties or [])]
    if spec:
        text += f" ({', '.join(spec)})"
    if not u.is_active:
        text += ", неактивен"
    return _with_gender(text, u.name)


def _significant(name: str) -> frozenset[str]:
    """Слова имени, по которым его узнают. Только «именные» — с заглавной буквы (не аббревиатуры вроде «ФИО»):
    обычные слова в записи имени («С3 карточка длинного ФИО») не должны превращать «карточку» в человека.
    Если имя записано целиком строчными — берём все слова."""
    words = [w for w in WORD_RE.findall(name or "") if len(w) >= 3 and norm(w) not in _GENERIC]
    proper = [w for w in words if w[0].isupper() and not (w.isupper() and len(w) <= 4)]
    if not proper and not any(w[0].isupper() for w in words):
        proper = words
    return frozenset(norm(w) for w in proper)


async def build_index(db: AsyncSession, scope, *, include_archived: bool = False,
                      include_inactive_staff: bool = False) -> Index:
    sq = select(Student)
    if not include_archived:
        sq = sq.where(Student.is_archived == False)  # noqa: E712
    students = (await db.execute(apply_scope(sq, Student.id, scope))).scalars().all()
    uq = select(User).where(User.role != UserRole.student)
    if not include_inactive_staff:
        uq = uq.where(User.is_active == True)  # noqa: E712
    staff = (await db.execute(uq)).scalars().all()
    cands = [Candidate("student", s.id, s.full_name, _student_subtitle(s), _significant(s.full_name))
             for s in students if s.full_name]
    cands += [Candidate("staff", u.id, u.name, staff_subtitle(u), _significant(u.name)) for u in staff if u.name]
    return Index(c for c in cands if c.words)


def find_mentions(index: Index, question: str) -> list[Mention]:
    """Упоминания людей в вопросе: подряд идущие слова одного имени — одно упоминание."""
    tokens = [(m.group(0), m.start(), m.end()) for m in WORD_RE.finditer(question or "")]
    mentions: list[Mention] = []
    i = 0
    while i < len(tokens):
        word, start, end = tokens[i]
        low = norm(word)
        if low in _SELF:
            mentions.append(Mention(word, start, end, is_self=True))
            i += 1
            continue
        if len(word) < 3 or low in _GENERIC or not index.lookup(word):
            i += 1
            continue
        # Жадно расширяем фрагмент, пока следующее слово сужает (а не обнуляет) круг кандидатов.
        j = i + 1
        cands = index.match(word)
        while j < len(tokens):
            nxt = tokens[j][0]
            if norm(nxt) in _GENERIC or not index.lookup(nxt):
                break
            between = question[tokens[j - 1][2]:tokens[j][1]]
            if between.strip() not in ("", "-"):
                break
            narrowed = index.match(question[start:tokens[j][2]])
            # Следующее слово — того же человека: круг кандидатов не пуст и только сужается.
            if not narrowed or not {id(c) for c in narrowed} <= {id(c) for c in cands}:
                break
            cands = narrowed
            j += 1
        span_end = tokens[j - 1][2]
        mentions.append(Mention(question[start:span_end], start, span_end, candidates=cands[:8]))
        i = j
    return mentions


def annotate(question: str, mentions: list[Mention], pseudo, user: User) -> tuple[str, str]:
    """Вопрос с метками вместо имён + блок «Распознано» для модели."""
    out, pos, lines = [], 0, []
    self_noted = False
    for m in mentions:
        if m.is_self:
            if not self_noted:
                lines.append(f"- «{m.text}» — это сам пользователь: {pseudo.staff(user.id, user.name)} "
                             f"({staff_subtitle(user)})")
                self_noted = True
            continue
        out.append(question[pos:m.start])
        if m.unique:
            c = m.unique
            label = pseudo.staff(c.id, c.name) if c.kind == "staff" else pseudo.student(c.id, c.name)
            lines.append(f"- {label} — {c.subtitle}")
        else:
            label = pseudo.label_for("query", m.text)
            variants = []
            for c in m.candidates:
                lbl = pseudo.staff(c.id, c.name) if c.kind == "staff" else pseudo.student(c.id, c.name)
                variants.append(f"{lbl} ({c.subtitle})")
            mixed = len({c.kind for c in m.candidates}) > 1
            lines.append(f"- {label} — неоднозначно, в базе несколько: {'; '.join(variants)}."
                         + (" Среди них есть и ученики, и сотрудники — скажи об этом." if mixed else "")
                         + " Называй каждого его меткой; если вопрос «кто это» — перечисли все варианты")
        out.append(label)
        pos = m.end
    out.append(question[pos:])
    block = ""
    if lines:
        block = ("\n\nРаспознано в вопросе (сервер нашёл в базе, метки можно передавать в инструменты):\n"
                 + "\n".join(lines))
    return "".join(out), block


async def resolve_question(db: AsyncSession, user: User, scope, question: str, pseudo,
                           known_names: list[str]) -> tuple[str, str, list[Mention]]:
    """Главная точка входа хода: вопрос → (вопрос с метками, блок «Распознано», упоминания).

    Остальные имена (не нашлись целиком, например вне скоупа) прячутся старым способом — меткой N.
    """
    index = await build_index(db, scope)
    mentions = pick_by_context(question, find_mentions(index, question))
    masked, block = annotate(question, mentions, pseudo, user)
    hint = role_without_name(question, mentions)
    if hint:
        block = (block or "\n\nРаспознано в вопросе (сервер нашёл в базе, метки можно передавать в инструменты):") \
            + "\n" + hint
    masked = pseudo.pseudonymize_question(masked, known_names)
    return masked, block, mentions


# Роль в команде ученика, названная без имени: «у менеджера МЗК», «у ведущих менторов».
_ROLE_PATTERNS = (
    (re.compile(r"\bмзк\b|менеджер\w*\s+сопровожд", re.IGNORECASE), "mzk_manager", "МЗК"),
    (re.compile(r"\bведущ\w*\s+ментор", re.IGNORECASE), "lead_mentor", "ведущий ментор"),
)


def role_without_name(question: str, mentions: list[Mention]) -> str | None:
    """Подсказка модели, когда роль названа без человека: считать по всем людям роли, а не переспрашивать.

    Модели (и Luna, и Terra) в таком вопросе находили нескольких МЗК и спрашивали «какого именно» —
    в CRM же «ученики у МЗК» — это разбивка по всем МЗК (как фильтр «Ответственный» в общей базе).
    """
    if any(m.unique and m.unique.kind == "staff" for m in mentions) or any(m.is_self for m in mentions):
        return None
    for pattern, dim, title in _ROLE_PATTERNS:
        if pattern.search(question or ""):
            return (f"- «{title}» названа роль без имени — это ВСЕ люди этой роли, не переспрашивай: "
                    f"query_metric(students, group_by=[{dim}], те же фильтры), а если просят «какие / кто» — "
                    f"ещё show=list с теми же фильтрами (в списке есть колонка «{title}»).")
    return None


# «Сколько у Айсулу студентов», «задачи учеников Айсулу» — у ученика своих учеников нет, значит это сотрудник.
# «ученика Айсулу», «студентке Айсулу» прямо перед именем — наоборот, ученик.
_PLURAL_STUDENTS = re.compile(r"\b(студент(ов|ы|ам|ами)|учени(ков|ки|кам|ками|ц)|клиент(ов|ы|ам)|подопечн\w*)\b",
                              re.IGNORECASE)
_SINGLE_STUDENT_BEFORE = re.compile(r"\b(ученик|ученика|ученику|ученице|ученицы|ученица|студент|студента|студенту|"
                                    r"студентк[аеиу]|абитуриент\w*)\s*$", re.IGNORECASE)


def pick_by_context(question: str, mentions: list[Mention]) -> list[Mention]:
    """Имя подходит и ученику, и сотруднику — выбрать по смыслу вопроса, а не переспрашивать."""
    q = question or ""
    for m in mentions:
        kinds = {c.kind for c in m.candidates}
        if len(kinds) < 2:
            continue
        if _SINGLE_STUDENT_BEFORE.search(q[:m.start]):
            keep = "student"
        elif _PLURAL_STUDENTS.search(q):
            keep = "staff"
        else:
            continue
        m.candidates = [c for c in m.candidates if c.kind == keep]
    return mentions
