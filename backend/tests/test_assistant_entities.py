"""Слой сущностей ассистента: имена в падежах, тёзки, ученик и сотрудник с одной фамилией."""
import uuid

from app.services.assistant.entities import (
    Candidate, Index, _significant, annotate, find_mentions, name_forms,
)
from app.services.assistant.pseudonym import Pseudonymizer


def _c(kind: str, name: str, subtitle: str = "") -> Candidate:
    return Candidate(kind, uuid.uuid4(), name, subtitle or kind, _significant(name))


INARA = _c("staff", "Раимбекова Инара Дархановна", "сотрудник, ментор")
DANA1 = _c("staff", "Дана Демо", "сотрудник, ментор")
DANA2 = _c("staff", "Ахметова Дана Ержановна", "сотрудник, ментор")
OSPANOV_STAFF = _c("staff", "[ТЕСТ] С6 Оспанов Ержан", "сотрудник, ментор")
OSPANOV_STUDENT = _c("student", "[ТЕСТ] Оспанов Ержан Талгатович", "ученик")
AYANA1 = _c("student", "Аяна Эдилбаева", "ученик, поступление 2027")
AYANA2 = _c("student", "[ТЕСТ] Фин Аяна Жумабаева 12", "ученик, поступление 2027")
NURAY = _c("student", "Жолдас Нұрай Бекболатқызы", "ученик")
INDEX = Index([INARA, DANA1, DANA2, OSPANOV_STAFF, OSPANOV_STUDENT, AYANA1, AYANA2, NURAY])


def _one(question: str) -> Candidate | None:
    ms = [m for m in find_mentions(INDEX, question) if not m.is_self]
    assert len(ms) == 1, ms
    return ms[0].unique


def test_name_forms_cover_cases():
    assert {"инары", "инаре", "инару", "инарой"} <= name_forms("Инара")
    assert {"оспанова", "оспанову", "оспановым"} <= name_forms("Оспанов")
    assert {"раимбековой", "раимбекову"} <= name_forms("Раимбекова")
    assert "нурая" in name_forms("Нұрай")


def test_staff_in_cases_and_patronymic():
    for q in ("сколько студентов у ментора Инара?", "Сколько учеников у Инары?", "Какие задачи просрочены у Раимбековой?",
              "Сколько открытых задач у Инары Дархановны?", "Сколько у Инары Раимбековой учеников 2027 года?"):
        assert _one(q) is INARA, q


def test_namesakes_are_ambiguous():
    ms = find_mentions(INDEX, "Сколько учеников у Даны?")
    assert len(ms) == 1 and {c.name for c in ms[0].candidates} == {"Дана Демо", "Ахметова Дана Ержановна"}
    assert _one("Сколько учеников у Ахметовой?") is DANA2


def test_student_and_staff_same_surname():
    ms = find_mentions(INDEX, "Оспанов — это ученик или ментор?")
    assert {c.kind for c in ms[0].candidates} == {"staff", "student"}
    # Полное ФИО с отчеством — уже однозначно ученик.
    assert _one("Что с Оспановым Ержаном Талгатовичем?") is OSPANOV_STUDENT


def test_first_and_last_name_narrow_down():
    assert _one("Кто ведёт Аяну Эдилбаеву?") is AYANA1
    assert len(find_mentions(INDEX, "Что с Аяной?")[0].candidates) == 2


def test_kazakh_letters_and_plain_spelling():
    assert _one("Жолдас Нұрай кто ментор?") is NURAY
    assert _one("кто ментор у Нурай?") is NURAY


def test_generic_words_are_not_people():
    assert find_mentions(INDEX, "Сколько учеников у каждого ментора в Корее?") == []


def test_annotate_gives_typed_labels_and_self():
    class U:
        id = uuid.uuid4()
        name = "Демо Ментор"
        role = "mentor"
        mentor_specialties: list = []
        is_active = True

    pseudo = Pseudonymizer()
    q = "сколько у меня учеников и сколько у Инары?"
    masked, block = annotate(q, find_mentions(INDEX, q), pseudo, U())
    assert "Инар" not in masked and "Раимбекова" not in block
    assert "U" in masked and "сотрудник, ментор" in block and "сам пользователь" in block
    q2 = "Сколько учеников у Даны?"
    masked2, block2 = annotate(q2, find_mentions(INDEX, q2), pseudo, U())
    assert "неоднозначно" in block2 and block2.count("U") >= 2


def test_junk_values_in_breakdown():
    from app.services.assistant import semantic
    from app.services.assistant.tools.metrics import _pct, is_junk

    country = semantic.metrics()["students"].dim("country")
    for bad in ("D", "Малайзия потом италия", "Италия & корея", "Бакл-италия", "Китай гонконг", "south korea"):
        assert is_junk(country, bad), bad
    for ok in ("Италия", "Корея", "Швейцария", "Португалия", None, ""):
        assert not is_junk(country, ok), ok
    assert _pct(1, 233) == "<1%" and _pct(55, 233) == "24%"


def test_common_words_inside_names_are_not_mentions():
    odd = _c("student", "[ТЕСТ] С3 карточка длинного ФИО")
    index = Index([odd, AYANA1])
    assert find_mentions(index, "Покажи карточку ученика Фин Даурен Сагындыков 11") == []
    assert _significant("айгерим нурланова") == frozenset({"айгерим", "нурланова"})


def test_gender_from_patronymic_or_surname():
    from app.services.assistant.entities import gender_of

    assert gender_of("Раимбекова Инара Дархановна") == "ж"
    assert gender_of("Жолдас Нұрай Бекболатқызы") == "ж"
    assert gender_of("[ТЕСТ] Оспанов Ержан Талгатович") == "м"
    assert gender_of("Айгерим Демо") is None
