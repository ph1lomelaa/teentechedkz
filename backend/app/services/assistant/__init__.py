"""ИИ-ассистент платформы.

Слои (план 30.11.2026):
- registry/tools — инструменты чтения с проверкой прав и скоупа;
- sql_tool — универсальный SELECT по views схемы assistant под ролью tte_assistant_ro;
- digest — сводки по большим объёмам (map-reduce на сервере);
- pseudonym/wrap — минимизация ПДн и защита от промпт-инъекций;
- llm/service — агентный цикл на OpenAI Responses API.
"""
