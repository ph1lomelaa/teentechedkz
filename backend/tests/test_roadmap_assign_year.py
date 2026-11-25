"""Год роадмапа при назначении: свой год или год шаблона (25.11.2026)."""
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError

from app.api.v1.endpoints import roadmaps
from app.models.roadmap import Roadmap
from app.models.user import UserRole
from app.schemas.roadmap import AssignRequest


class AssignRequestYearTests(unittest.TestCase):
    def test_year_optional(self):
        self.assertIsNone(AssignRequest(student_id=uuid.uuid4()).year)

    def test_year_bounds(self):
        self.assertEqual(AssignRequest(student_id=uuid.uuid4(), year=2031).year, 2031)
        for bad in (1999, 2201):
            with self.assertRaises(ValidationError):
                AssignRequest(student_id=uuid.uuid4(), year=bad)


class AssignTemplateYearTests(unittest.IsolatedAsyncioTestCase):
    async def _assign(self, year):
        tpl = SimpleNamespace(id=uuid.uuid4(), name="Корея UG", country_name="Корея", degree="bachelor", year=2027, stages=[])
        db = MagicMock()
        db.flush = AsyncMock()
        db.commit = AsyncMock()
        user = SimpleNamespace(id=uuid.uuid4(), role=UserRole.mentor)
        body = AssignRequest(student_id=uuid.uuid4(), year=year)
        with patch.object(roadmaps, "_assert_staff", AsyncMock()), \
             patch.object(roadmaps, "_get_template_or_404", AsyncMock(return_value=tpl)), \
             patch.object(roadmaps, "ensure_assignment_exists", AsyncMock()), \
             patch.object(roadmaps, "_load_roadmap", AsyncMock(return_value="loaded")):
            result = await roadmaps.assign_template(tpl.id, body, user, db)
        self.assertEqual(result, "loaded")
        added = [c.args[0] for c in db.add.call_args_list if isinstance(c.args[0], Roadmap)]
        self.assertEqual(len(added), 1)
        return added[0]

    async def test_explicit_year_overrides_template(self):
        self.assertEqual((await self._assign(2028)).year, 2028)

    async def test_without_year_uses_template_year(self):
        self.assertEqual((await self._assign(None)).year, 2027)


if __name__ == "__main__":
    unittest.main()
