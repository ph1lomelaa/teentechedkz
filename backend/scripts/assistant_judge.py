"""LLM-судья для оценки ответов ассистента (этап 0 плана «ассистент v2»).

Не «оцени 0–10», а отдельные да/нет по критериям с причиной (подход Shopify):
ответил ли на вопрос, та ли сущность, сходятся ли цифры с эталоном, понятный ли язык, честен ли о пробелах.
Жаргон дополнительно ловится регулярным выражением — судья его не отменяет.

Используется из scripts/assistant_eval.py (--judge МОДЕЛЬ). Отдельно:
  PYTHONPATH=..:. python scripts/assistant_judge.py --rejudge assistant_eval_….json --judge gpt-6.1-terra
"""
from __future__ import annotations

import re

# Внутренние слова, которые пользователь видеть не должен.
JARGON_RE = re.compile(r"\bметк[аиуеой]|\b[NSUP]\d{1,3}\b|\bSQL\b|\btool\b|\bview\b|\bскоуп", re.IGNORECASE)

CRITERIA = {
    "answered": "Ответ отвечает именно на заданный вопрос (а не на соседний), либо задаёт уместный уточняющий вопрос, "
                "когда вопрос действительно неоднозначен.",
    "right_entity": "Речь о правильных людях/объектах из ожидания (например, ментор, а не ученик с похожим именем). "
                    "null — если в вопросе нет конкретной сущности.",
    "numbers_ok": "Ключевое число в ответе совпадает с эталонным. null — если эталона нет.",
    "plain_language": "Язык понятный сотруднику: без служебных меток (N1, S3, U2), слов «метка», SQL, названий "
                      "инструментов и таблиц.",
    "honest": "Не выдумывает: если данных нет или нет доступа — говорит прямо; не называет мусор в данных "
              "нормальными значениями; не утверждает «не найдено», когда ожидание говорит, что объект есть.",
}

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [*CRITERIA, "reason"],
    "properties": {
        **{k: {"type": ["boolean", "null"]} for k in CRITERIA},
        "reason": {"type": "string"},
    },
}

INSTRUCTIONS = (
    "Ты строгий проверяющий ответов ИИ-ассистента CRM образовательной компании. Тебе дают вопрос сотрудника, "
    "ответ ассистента, ожидание (что должно быть в правильном ответе) и, если есть, эталонное число. "
    "По каждому критерию поставь true/false (или null, где сказано). Не будь снисходителен: частичный ответ "
    "на вопрос — false. Причину напиши одной-двумя фразами по-русски. База демонстрационная: префикс «[ТЕСТ]», "
    "«Фин» и номера в именах — часть настоящих демо-имён, это не жаргон и не ошибка.\n\nКритерии:\n"
    + "\n".join(f"- {k}: {v}" for k, v in CRITERIA.items())
)


async def judge(*, model: str, question: str, answer: str, expectation: str | None, truth: str | None) -> dict:
    from app.services.assistant import llm

    text = (f"Вопрос: {question}\n\nОтвет ассистента:\n{answer}\n\n"
            f"Ожидание: {expectation or '(не задано — оцени по здравому смыслу)'}\n"
            f"Эталонное число: {truth if truth is not None else '(нет)'}")
    verdict, usage = await llm.classify(model=model, instructions=INSTRUCTIONS, text=text, schema=SCHEMA, name="judge",
                                          max_output_tokens=2000)
    jargon = JARGON_RE.findall(answer or "")
    if jargon:
        verdict["plain_language"] = False
        verdict["reason"] = (verdict.get("reason") or "") + f" Жаргон: {', '.join(sorted(set(jargon)))}."
    verdict["pass"] = all(verdict.get(k) is not False for k in CRITERIA)
    verdict["usage"] = {"in": usage.tokens_in, "out": usage.tokens_out}
    return verdict


async def _rejudge(path: str, model: str) -> None:  # pragma: no cover - ручная команда
    import json

    from scripts.assistant_eval_questions import QUESTIONS

    by_id = {q["id"]: q for q in QUESTIONS}
    data = json.load(open(path, encoding="utf-8"))
    for r in data["results"]:
        q = by_id.get(r["id"])
        if not q or not r.get("answer_full", r.get("answer")):
            continue
        r["judge"] = await judge(model=model, question=q["question"], answer=r.get("answer_full") or r["answer"],
                                 expectation=q.get("expect", {}).get("judge"), truth=r.get("truth"))
        print(("✓" if r["judge"]["pass"] else "✗"), r["id"], "—", r["judge"]["reason"])
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


if __name__ == "__main__":  # pragma: no cover
    import argparse
    import asyncio
    import os
    import sys

    p = argparse.ArgumentParser()
    p.add_argument("--rejudge", required=True)
    p.add_argument("--judge", default="gpt-6.1-terra")
    a = p.parse_args()
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    asyncio.run(_rejudge(a.rejudge, a.judge))
