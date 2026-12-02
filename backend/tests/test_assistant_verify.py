"""Проверка ответа ассистента по смыслу (v2, этап 4)."""
import uuid

from app.services.assistant.entities import Candidate, Mention
from app.services.assistant.pseudonym import Pseudonymizer
from app.services.assistant.verify import check

INARA = Candidate("staff", uuid.uuid4(), "Раимбекова Инара Дархановна", "сотрудник, ментор", frozenset({"инара"}))


def _m():
    return [Mention("Инары", 0, 5, candidates=[INARA])]


def test_not_found_when_server_recognized_person():
    p = Pseudonymizer()
    reason, hint = check("Сколько учеников у Инары?", "Сотрудник не найден в платформе.", _m(), p, has_display=False)
    assert reason == "not_found_but_recognized"
    assert "Инара" not in hint and "Раимбекова" not in hint and "U1" in hint  # модели — только метка


def test_jargon_and_missing_number():
    p = Pseudonymizer()
    assert check("Кто ментор?", "Уточните метку ментора", [], p, has_display=False)[0] == "jargon"
    assert check("Сколько задач?", "Задачи есть у нескольких учеников.", [], p, has_display=False)[0] == "no_number"
    assert check("Сколько задач?", "Просроченных задач нет.", [], p, has_display=False) is None
    assert check("Сколько задач?", "Всего 5 задач.", [], p, has_display=False) is None
    assert check("Сколько учеников у Даны?", "Уточните, о какой Дане речь.", [], p, has_display=False) is None


def test_good_answer_passes():
    assert check("Сколько учеников у Инары?", "У Инары 6 учеников.", _m(), Pseudonymizer(), has_display=True) is None


def test_memory_block_is_pseudonymized():
    from app.models.assistant import AssistantMemory
    from app.services.assistant.memory import model_block

    m = AssistantMemory(text="Инара Раимбекова — это ведущий ментор, телефон +7 701 000 00 00", entity_refs=[])
    block = model_block([m], Pseudonymizer(), ["Раимбекова Инара Дархановна"])
    assert "Поправки команды" in block
    assert "Раимбекова" not in block and "Инара" not in block and "701" not in block


def test_short_names_in_answer_text_and_bracket_links():
    from app.services.assistant.display import student_link
    from app.services.assistant.pseudonym import short_name

    p = Pseudonymizer()
    u = p.staff(uuid.uuid4(), "Раимбекова Инара Дархановна")
    s = p.student(uuid.uuid4(), "Жолдас Нұрай Бекболатқызы")
    assert p.restore_text(f"Ментор {u} ведёт {s}") == "Ментор Раимбекова Инара ведёт Жолдас Нұрай"
    assert p.restore(u) == "Раимбекова Инара Дархановна"  # в аргументах — полное ФИО
    assert short_name("Айгерим Демо") == "Айгерим Демо"
    assert student_link("[ТЕСТ] Фин Арман 35", "x") == "[\\[ТЕСТ\\] Фин Арман 35](/workspace/students/x)"


def test_genitive_after_preposition():
    from app.services.assistant.pseudonym import genitive

    assert genitive("Раимбекова Инара") == "Раимбековой Инары"
    assert genitive("Оспанов Ержан") == "Оспанова Ержана"
    assert genitive("Ковальская Анна") == "Ковальской Анны"
    assert genitive("Касымова Томирис") == "Касымовой Томирис"  # женское имя на согласную не склоняется
    for keep in ("Айгерим Демо", "[ТЕСТ] Фин Аяна 12", "Жолдас Нұрай"):
        assert genitive(keep) == keep
    p = Pseudonymizer()
    u = p.staff(uuid.uuid4(), "Раимбекова Инара Дархановна")
    assert p.restore_text(f"У {u} 6 учеников, ментор {u}") == "У Раимбековой Инары 6 учеников, ментор Раимбекова Инара"


def test_zero_in_words_is_a_number():
    p = Pseudonymizer()
    for a in ("В декабре договоров не подписывали.", "Встреч на прошлой неделе не было.", "Платежей вчера не поступало."):
        assert check("Сколько договоров?", a, [], p, has_display=False) is None, a


def test_mixed_kinds_requires_both():
    stud = Candidate("student", uuid.uuid4(), "Оспанов Ержан Талгатович", "ученик", frozenset({"оспанов"}))
    staff = Candidate("staff", uuid.uuid4(), "Оспанов Ержан", "сотрудник, ментор", frozenset({"оспанов"}))
    ms = [Mention("Оспанов", 0, 7, candidates=[staff, stud])]
    p = Pseudonymizer()
    assert check("Оспанов — кто это?", "Оспанов Ержан — ученик 2026 года.", ms, p, has_display=False)[0] == "mixed_kinds"
    assert check("Оспанов — кто это?", "Есть ученик Оспанов Ержан и ментор Оспанов Ержан.", ms, p,
                 has_display=False) is None


def test_genitive_after_nouns():
    p = Pseudonymizer()
    u = p.staff(uuid.uuid4(), "Раимбекова Инара Дархановна")
    assert p.restore_text(f"нагрузку {u} посмотреть нельзя") == "нагрузку Раимбековой Инары посмотреть нельзя"
    assert p.restore_text(f"ученики {u}: 6") == "ученики Раимбековой Инары: 6"
    assert p.restore_text(f"Ментор {u} ведёт 6") == "Ментор Раимбекова Инара ведёт 6"
