"""Ассистент считает учеников так же, как экран «Ученики» (общая база).

Для каждого фильтра — год, МЗК, ведущий ментор, «Ответственный», страна, статус —
число из query_metric сравнивается с total списка /students. Данные заводятся
тестом с ловушками прода: МЗК в договоре не совпадает с командой, плейсхолдер
«required», статус из Notion поверх договора, страна в разных написаниях и не в
основной заявке, архив, снятое назначение. Сверка идёт и по всей базе — на демо-базе
стенда это проверяет и её данные.

ASSISTANT_TEST_DATABASE_URL / ASSISTANT_TEST_RO_DATABASE_URL — как у test_assistant_db.py.
"""
import asyncio
import os
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

URL = os.getenv("ASSISTANT_TEST_DATABASE_URL", "")
RO_URL = os.getenv("ASSISTANT_TEST_RO_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(not (URL and RO_URL), reason="Requires an isolated assistant test database")

YEAR = 2039
MARK = "ZZсверка"


def list_kwargs(**overrides):
    base = dict(search=None, pipeline_status=None, pipeline_statuses=None, pipeline_status_operator="is",
                intake_year=None, degree_level=None, mzk_manager_id=None, lead_mentor_id=None, country=None,
                country_primary_only=False, mentor_id=None, mentor_name=None, mzk_name=None, missing_role=None,
                service_type=None, scope="all", assignment_role=None, page=1, size=1, intake_years=None,
                degrees=None, countries=None, responsible_ids=None, responsible_names=None, assignment_roles=None,
                service_types=None, notion_link=None, created_from=None, created_to=None)
    base.update(overrides)
    return base


async def seed(db):
    from app.core.security import hash_password as get_password_hash
    from app.models.application import Application, SubmissionStatus
    from app.models.contract import Contract, PipelineStatus
    from app.models.mentor_assignment import MentorAssignment, MentorRole
    from app.models.notion_snapshot import NotionMatchStatus, NotionSnapshot
    from app.models.student import DegreeLevel, Student
    from app.models.user import User, UserRole

    pw = get_password_hash("x" * 12)

    def staff(name, role):
        u = User(name=f"{name} {MARK}", email=f"{uuid.uuid4().hex[:10]}@cons.test", hashed_password=pw, role=role)
        db.add(u)
        return u

    admin = staff("Админ", UserRole.admin)
    lead = staff("Ведущая", UserRole.mentor)
    mzk_b = staff("Бмзк", UserRole.mzk_manager)
    mzk_c = staff("Цмзк", UserRole.mzk_manager)
    await db.flush()

    def student(n, archived=False):
        s = Student(full_name=f"Ученик{n} {MARK}", phone=f"+7700{n:07d}", degree_level=DegreeLevel.undergraduate,
                    intake_year=YEAR, is_archived=archived)
        db.add(s)
        return s

    s1, s2, s3, s4, s5 = student(1), student(2), student(3, archived=True), student(4), student(5)
    await db.flush()

    def team(s, who, role, active=True, status="active"):
        db.add(MentorAssignment(student_id=s.id, mentor_id=who.id if who else None, role=role,
                                is_active=active, assignment_status=status))

    def app(s, country, primary):
        db.add(Application(student_id=s.id, university="U", country=country, is_primary=primary,
                           submission_status=SubmissionStatus.not_started))

    # s1: команда — ведущая и МЗК Б, в договоре МЗК Ц; договор «пауза», Notion — «Активная работа».
    team(s1, lead, MentorRole.lead)
    team(s1, mzk_b, MentorRole.mzk)
    db.add(Contract(student_id=s1.id, mzk_manager_id=mzk_c.id, pipeline_status=PipelineStatus.paused))
    db.add(NotionSnapshot(notion_page_id=uuid.uuid4().hex, raw_properties={}, student_id=s1.id,
                          normalized_data={"payment_status_raw": "Активная работа"}, status=NotionMatchStatus.linked))
    app(s1, "южная корея", True)
    app(s1, "usa", False)
    # s2: плейсхолдер МЗК без человека + активный МЗК Ц; Корея — не основная заявка.
    team(s2, None, MentorRole.mzk, status="required")
    team(s2, mzk_c, MentorRole.mzk)
    app(s2, "Канада", True)
    app(s2, "Korea", False)
    # s3: архив — в общей базе не виден.
    team(s3, lead, MentorRole.lead)
    app(s3, "Корея", True)
    # s4: без команды, МЗК только в договоре; «на визе».
    db.add(Contract(student_id=s4.id, mzk_manager_id=mzk_b.id, pipeline_status=PipelineStatus.on_visa))
    # s5: ведущая снята, МЗК Б активен; без договора и заявок.
    team(s5, lead, MentorRole.lead, active=False)
    team(s5, mzk_b, MentorRole.mzk)
    await db.commit()
    return admin, {"lead": lead, "mzk_b": mzk_b, "mzk_c": mzk_c}, [s1, s2, s3, s4, s5]


async def cleanup(db):
    from app.models.notion_snapshot import NotionSnapshot
    from app.models.student import Student
    from app.models.user import User

    ids = list((await db.execute(select(Student.id).where(Student.full_name.like(f"%{MARK}")))).scalars())
    if ids:
        await db.execute(delete(NotionSnapshot).where(NotionSnapshot.student_id.in_(ids)))
        await db.execute(delete(Student).where(Student.id.in_(ids)))
    await db.execute(delete(User).where(User.name.like(f"%{MARK}")))
    await db.commit()


def test_assistant_counts_match_students_screen(monkeypatch):
    from app.api.v1.endpoints.students import list_students
    from app.core import database
    from app.core.config import settings
    from app.services.assistant import sql_tool
    from app.services.assistant.pseudonym import Pseudonymizer
    from app.services.assistant.registry import ToolContext, user_grants
    from app.services.assistant.tools.metrics import QueryMetricParams, query_metric

    async def scenario():
        engine = create_async_engine(URL)
        sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        monkeypatch.setattr(database, "engine", engine)
        monkeypatch.setattr(settings, "ASSISTANT_DATABASE_URL", RO_URL)
        monkeypatch.setattr(sql_tool, "_ro_engine", None)
        try:
            async with sessions() as db:
                await cleanup(db)
                admin, people, students = await seed(db)

            async def platform(**f):
                async with sessions() as db:
                    return (await list_students(db=db, current_user=admin, **list_kwargs(**f)))["total"]

            async def assistant(**filters):
                async with sessions() as db:
                    ctx = ToolContext(db=db, user=admin, scope=None, pseudo=Pseudonymizer(), grants=user_grants(admin))
                    res = await query_metric(ctx, QueryMetricParams(metric="students", filters=filters))
                    return int(res.rows[0]["value"])

            checks: list[tuple[str, dict, dict, int | None]] = [
                ("год", {"intake_years": str(YEAR)}, {"intake_year": YEAR}, 4),
                ("МЗК Б", {"intake_years": str(YEAR), "mzk_manager_id": people["mzk_b"].id},
                 {"intake_year": YEAR, "mzk_manager": str(people["mzk_b"].id)}, 2),
                ("МЗК Ц", {"intake_years": str(YEAR), "mzk_manager_id": people["mzk_c"].id},
                 {"intake_year": YEAR, "mzk_manager": str(people["mzk_c"].id)}, 1),
                ("ведущая", {"intake_years": str(YEAR), "lead_mentor_id": people["lead"].id},
                 {"intake_year": YEAR, "lead_mentor": str(people["lead"].id)}, 1),
                ("ответственная", {"intake_years": str(YEAR), "responsible_ids": str(people["lead"].id)},
                 {"intake_year": YEAR, "responsible": str(people["lead"].id)}, 1),
                ("ответственный Б", {"intake_years": str(YEAR), "responsible_ids": str(people["mzk_b"].id)},
                 {"intake_year": YEAR, "responsible": str(people["mzk_b"].id)}, 2),
                ("без МЗК", {"intake_years": str(YEAR), "missing_role": "mzk"},
                 {"intake_year": YEAR, "mzk_manager": "none"}, 1),
                ("без ведущего", {"intake_years": str(YEAR), "missing_role": "lead"},
                 {"intake_year": YEAR, "lead_mentor": "none"}, 3),
                ("Корея", {"intake_years": str(YEAR), "countries": "Корея"}, {"intake_year": YEAR, "country": "корея"}, 2),
                ("США", {"intake_years": str(YEAR), "countries": "США"}, {"intake_year": YEAR, "country": "США"}, 1),
                ("в работе", {"intake_years": str(YEAR), "pipeline_statuses": "active_work"},
                 {"intake_year": YEAR, "pipeline_status": "active_work"}, 1),
                ("пауза", {"intake_years": str(YEAR), "pipeline_statuses": "paused"},
                 {"intake_year": YEAR, "pipeline_status": "paused"}, 0),
                ("на визе", {"intake_years": str(YEAR), "pipeline_statuses": "on_visa"},
                 {"intake_year": YEAR, "pipeline_status": "on_visa"}, 1),
                ("без статуса", {"intake_years": str(YEAR), "pipeline_statuses": "no_status"},
                 {"intake_year": YEAR, "pipeline_status": "no_status"}, 2),
            ]
            mismatches = []
            for name, pf, af, expected in checks:
                p, a = await platform(**pf), await assistant(**af)
                if p != a or (expected is not None and p != expected):
                    mismatches.append(f"{name}: экран {p}, ассистент {a}, ожидалось {expected}")

            # Вся база: каждый год, каждая страна из заявок, каждый статус.
            from app.models.application import Application
            from app.models.contract import PipelineStatus
            from app.models.student import Student
            from app.services.student_countries import application_country_expr

            async with sessions() as db:
                years = sorted({y for y in (await db.execute(select(Student.intake_year).where(
                    Student.is_archived == False))).scalars() if y})  # noqa: E712
                countries = sorted({c for c in (await db.execute(select(application_country_expr()).where(
                    Application.country.is_not(None)))).scalars() if c and "," not in c})
            for y in years:
                p, a = await platform(intake_years=str(y)), await assistant(intake_year=y)
                if p != a:
                    mismatches.append(f"вся база, год {y}: экран {p}, ассистент {a}")
            for c in countries[:40]:
                p, a = await platform(countries=c), await assistant(country=c)
                if p != a:
                    mismatches.append(f"вся база, страна {c}: экран {p}, ассистент {a}")
            for st in PipelineStatus:
                p, a = await platform(pipeline_statuses=st.value), await assistant(pipeline_status=st.value)
                if p != a:
                    mismatches.append(f"вся база, статус {st.value}: экран {p}, ассистент {a}")
            assert not mismatches, "\n".join(mismatches)
        finally:
            async with sessions() as db:
                await cleanup(db)
            await sql_tool.ro_engine().dispose()
            await engine.dispose()

    asyncio.run(scenario())
