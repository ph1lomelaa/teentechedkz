"""Полнота периметра ассистента: каждая таблица — во view или в исключениях с причиной.

Новая таблица без решения валит тест: её нужно либо описать view с правилом
видимости (app/services/assistant/views.py), либо внести в EXCLUDED_TABLES.
"""
import re
import unittest

import app.models  # noqa: F401
from app.core.database import Base
from app.services.assistant.platform_map import view_columns
from app.services.assistant.views import EXCLUDED_TABLES, VIEWS, VISIBILITY_RULES

_SENSITIVE = re.compile(r"(phone|email|iin|password|hashed|token|telegram_id|telegram_user_id|username|ip$|user_agent)")


class ViewCoverageTests(unittest.TestCase):
    def test_every_table_is_covered_or_excluded(self) -> None:
        covered = {t for v in VIEWS for t in v.tables}
        missing = sorted(set(Base.metadata.tables) - covered - set(EXCLUDED_TABLES))
        self.assertEqual(missing, [], "Таблицы без решения: добавьте view или исключение с причиной")

    def test_no_table_is_both_covered_and_excluded(self) -> None:
        covered = {t for v in VIEWS for t in v.tables}
        self.assertEqual(sorted(covered & set(EXCLUDED_TABLES)), [])

    def test_exclusions_have_reasons_and_exist(self) -> None:
        for table, reason in EXCLUDED_TABLES.items():
            with self.subTest(table=table):
                self.assertIn(table, Base.metadata.tables)
                self.assertTrue(reason.strip())

    def test_every_view_has_its_visibility_filter(self) -> None:
        for view in VIEWS:
            with self.subTest(view=view.name):
                self.assertIn(view.rule, VISIBILITY_RULES)
                fragment = VISIBILITY_RULES[view.rule][1]
                if fragment:
                    self.assertIn(fragment, view.sql)
                if view.rule == "student_scope":
                    self.assertIn("assistant.scope_ids()", view.sql)
                if view.rule == "finance":
                    self.assertIn("assistant.has_perm('finance_desk:view')", view.sql)

    def test_reference_views_have_no_student_data(self) -> None:
        for view in VIEWS:
            if view.rule != "reference":
                continue
            cols = {c["column"] for c in view_columns(view)}
            with self.subTest(view=view.name):
                self.assertNotIn("student_id", cols)

    def test_no_sensitive_columns(self) -> None:
        for view in VIEWS:
            for c in view_columns(view):
                with self.subTest(view=view.name, column=c["column"]):
                    self.assertIsNone(_SENSITIVE.search(c["column"]))

    def test_every_column_is_described(self) -> None:
        for view in VIEWS:
            for c in view_columns(view):
                with self.subTest(view=view.name, column=c["column"]):
                    self.assertTrue(c["hint"], "добавьте пояснение в platform_map.COLUMN_HINTS/VIEW_COLUMN_HINTS")

    def test_view_names_are_unique(self) -> None:
        names = [v.name for v in VIEWS]
        self.assertEqual(len(names), len(set(names)))


if __name__ == "__main__":
    unittest.main()
