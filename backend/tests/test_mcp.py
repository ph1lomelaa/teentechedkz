"""MCP для Claude: OAuth 2.1 (DCR + PKCE + refresh) и инструменты с правами пользователя.

Без БД — проверки PKCE и адресов возврата. С БД (ASSISTANT_TEST_*, как test_assistant_db.py) — весь путь:
регистрация клиента → «Разрешить» → токен → initialize / tools/list / tools/call → отзыв.
"""
import asyncio
import base64
import hashlib
import os
import secrets
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

URL = os.getenv("ASSISTANT_TEST_DATABASE_URL", "")
RO_URL = os.getenv("ASSISTANT_TEST_RO_DATABASE_URL", "")
needs_db = pytest.mark.skipif(not (URL and RO_URL), reason="Requires an isolated assistant test database")
MARK = "ZZmcp"


def test_pkce_and_redirects():
    from app.api.v1.endpoints.mcp import _pkce_ok, _redirect_ok

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert _pkce_ok(verifier, challenge)
    assert not _pkce_ok(verifier + "x", challenge)
    assert not _pkce_ok("short", challenge)
    assert _redirect_ok("https://claude.ai/api/mcp/auth_callback")
    assert _redirect_ok("http://localhost:6274/oauth/callback")
    assert not _redirect_ok("http://evil.example/cb")
    assert not _redirect_ok("javascript:alert(1)")
    assert not _redirect_ok("https://claude.ai/cb#frag")


def test_mcp_disabled_by_default():
    from app.core.config import Settings

    assert Settings.model_fields["MCP_ENABLED"].default is False


def test_platform_catalog_and_guards():
    from types import SimpleNamespace

    from app.models.user import UserRole
    from app.services import mcp_platform as mp

    cat = mp.catalog()
    sections = {e["section"] for e in cat}
    assert {"students", "acts", "finance", "roadmap-tasks"} <= sections
    assert not sections & mp.DENY_SECTIONS  # вход, OAuth, пароли порталов — не видны совсем
    assert all(e["kind"] == "closed" for e in cat if e["section"] in mp.READ_ONLY_SECTIONS and e["method"] != "GET")
    assert mp.match("PATCH", "/api/v1/students/" + str(uuid.uuid4()))["path"] == "/api/v1/students/{student_id}"
    assert mp.match("GET", "/api/v1/auth/me") is None
    assert mp._allowed("/api/v1/users/x", "DELETE") and mp._allowed("/api/v1/credentials/x", "GET")
    assert mp._norm_path("students?x=1") == "/api/v1/students"
    found = mp.search_catalog("акт", kind="change")
    assert found["total"] and all(e["kind"] == "change" for e in found["endpoints"])
    assert "sections" in mp.search_catalog()
    assert "Как работать через инструменты" in mp.guide()

    def user(role, grants=()):
        return SimpleNamespace(is_active=True, role=role, permission_grants=list(grants))
    assert mp.can_edit(user(UserRole.admin)) and mp.can_edit(user(UserRole.academic_head))
    assert not mp.can_edit(user(UserRole.mentor))
    assert mp.can_edit(user(UserRole.mentor, ["assistant_mcp:edit"]))


@needs_db
def test_mcp_oauth_and_tools(monkeypatch):
    from app.core import database
    from app.core.config import settings
    from app.core.database import get_db
    from app.core.deps import get_current_user
    from app.main import app
    from app.models.oauth import OAuthClient, OAuthToken
    from app.models.student import DegreeLevel, Student
    from app.models.mentor_assignment import MentorAssignment, MentorRole
    from app.models.user import User, UserRole
    from app.services import rate_limit
    from app.services.assistant import sql_tool

    async def scenario():
        engine = create_async_engine(URL)
        sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
        monkeypatch.setattr(database, "engine", engine)
        monkeypatch.setattr(settings, "MCP_ENABLED", True)
        monkeypatch.setattr(settings, "MCP_PUBLIC_URL", "https://tte.test")
        monkeypatch.setattr(settings, "ASSISTANT_DATABASE_URL", RO_URL)
        monkeypatch.setattr(sql_tool, "_ro_engine", None)

        async def no_limit(*a, **k):
            return True, 0
        monkeypatch.setattr(rate_limit, "_hit", no_limit)

        async def db_dep():
            async with sessions() as s:
                yield s

        current = {}
        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = lambda: current["user"]
        try:
            async with sessions() as db:
                await db.execute(delete(Student).where(Student.full_name.like(f"%{MARK}")))
                await db.execute(delete(User).where(User.name.like(f"%{MARK}")))
                head = User(name=f"Руководитель {MARK}", email=f"{uuid.uuid4().hex[:8]}@mcp.test", hashed_password="x",
                            role=UserRole.academic_head)
                mentor = User(name=f"Ментор {MARK}", email=f"{uuid.uuid4().hex[:8]}@mcp.test", hashed_password="x",
                              role=UserRole.mentor)
                db.add_all([head, mentor])
                await db.flush()
                mine = Student(full_name=f"Свой {MARK}", phone="+77001112233", degree_level=DegreeLevel.undergraduate,
                               intake_year=2040)
                other = Student(full_name=f"Чужой {MARK}", phone="+77001112234", degree_level=DegreeLevel.undergraduate,
                                intake_year=2040)
                db.add_all([mine, other])
                await db.flush()
                db.add(MentorAssignment(student_id=mine.id, mentor_id=mentor.id, role=MentorRole.lead, is_active=True,
                                        assignment_status="active"))
                await db.commit()

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
                # Без токена — 401 и ссылка на метаданные.
                r = await c.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
                assert r.status_code == 401 and "resource_metadata=" in r.headers["www-authenticate"]
                meta = (await c.get("/.well-known/oauth-authorization-server/api/v1/oauth")).json()
                assert meta["token_endpoint"] == "https://tte.test/api/v1/oauth/token"
                assert (await c.get("/api/v1/oauth/protected-resource")).json()["resource"] == "https://tte.test/api/v1/mcp"

                cb = "https://claude.ai/api/mcp/auth_callback"
                reg = await c.post("/api/v1/oauth/register", json={"redirect_uris": [cb], "client_name": f"Claude {MARK}"})
                assert reg.status_code == 201
                client_id = reg.json()["client_id"]
                assert (await c.post("/api/v1/oauth/register", json={"redirect_uris": ["http://evil.test/cb"]})).status_code == 400

                async def login(user):
                    current["user"] = user
                    verifier = secrets.token_urlsafe(48)
                    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
                    req = {"client_id": client_id, "redirect_uri": cb, "code_challenge": challenge,
                           "code_challenge_method": "S256", "state": "xyz"}
                    r = await c.post("/api/v1/oauth/authorize/approve", json=req)
                    if r.status_code != 200:
                        return r
                    target = r.json()["redirect_to"]
                    assert target.startswith(cb) and "state=xyz" in target
                    code = target.split("code=")[1].split("&")[0]
                    # Чужой verifier — отказ; код после этого ещё годен (не потрачен)?
                    bad = await c.post("/api/v1/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                                                     "client_id": client_id, "redirect_uri": cb,
                                                                     "code_verifier": secrets.token_urlsafe(48)})
                    assert bad.status_code == 400
                    ok = await c.post("/api/v1/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                                                    "client_id": client_id, "redirect_uri": cb,
                                                                    "code_verifier": verifier})
                    assert ok.status_code == 200, ok.text
                    again = await c.post("/api/v1/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                                                       "client_id": client_id, "redirect_uri": cb,
                                                                       "code_verifier": verifier})
                    assert again.status_code == 400  # код одноразовый
                    return ok.json()

                # Ментору право не дано — подключить нельзя.
                denied = await login(mentor)
                assert denied.status_code == 403

                tokens = await login(head)

                async def rpc(tok, method, params=None, id_=1):
                    return await c.post("/api/v1/mcp", headers={"Authorization": f"Bearer {tok}"},
                                        json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}})

                init = (await rpc(tokens["access_token"], "initialize", {"protocolVersion": "2025-06-18"})).json()
                assert init["result"]["protocolVersion"] == "2025-06-18"
                note = await c.post("/api/v1/mcp", headers={"Authorization": f"Bearer {tokens['access_token']}"},
                                    json={"jsonrpc": "2.0", "method": "notifications/initialized"})
                assert note.status_code == 202
                names = {t["name"] for t in (await rpc(tokens["access_token"], "tools/list")).json()["result"]["tools"]}
                assert {"find", "get_record", "query_metric"} <= names and "run_sql" not in names
                call = (await rpc(tokens["access_token"], "tools/call",
                                  {"name": "query_metric", "arguments": {"metric": "students",
                                                                         "filters": {"intake_year": 2040}}})).json()
                assert not call["result"]["isError"], call
                assert '"value": 2' in call["result"]["content"][0]["text"]
                found = (await rpc(tokens["access_token"], "tools/call",
                                   {"name": "find", "arguments": {"query": f"Свой {MARK}"}})).json()
                assert f"Свой {MARK}" in found["result"]["content"][0]["text"]  # настоящее имя, не метка

                # Вся платформа: справочник, каталог, чтение, изменение только через подтверждение.
                assert {"platform_guide", "platform_api_read", "platform_confirm_change"} <= names
                tok = tokens["access_token"]
                guide = (await rpc(tok, "tools/call", {"name": "platform_guide", "arguments": {}})).json()
                assert "Как работать" in guide["result"]["content"][0]["text"]
                read = (await rpc(tok, "tools/call", {"name": "platform_api_read",
                                                      "arguments": {"path": f"/api/v1/students/{mine.id}"}})).json()
                assert f"Свой {MARK}" in read["result"]["content"][0]["text"], read
                denied_read = (await rpc(tok, "tools/call", {"name": "platform_api_read",
                                                             "arguments": {"path": "/api/v1/auth/me"}})).json()
                assert denied_read["result"]["isError"]
                prep = (await rpc(tok, "tools/call", {"name": "platform_prepare_change", "arguments": {
                    "method": "PATCH", "path": f"/api/v1/students/{mine.id}", "body": {"city": "Алматы"},
                    "summary": "Город ученика — Алматы"}})).json()
                assert not prep["result"]["isError"], prep
                import json as _json
                draft = _json.loads(prep["result"]["content"][0]["text"])
                assert draft["current_state"] and draft["will_do"]["body"] == {"city": "Алматы"}
                async with sessions() as db:
                    assert (await db.get(Student, mine.id)).city != "Алматы"  # черновик ничего не меняет
                done = (await rpc(tok, "tools/call", {"name": "platform_confirm_change",
                                                      "arguments": {"confirm_id": draft["confirm_id"]}})).json()
                assert not done["result"]["isError"], done
                async with sessions() as db:
                    assert (await db.get(Student, mine.id)).city == "Алматы"
                twice = (await rpc(tok, "tools/call", {"name": "platform_confirm_change",
                                                       "arguments": {"confirm_id": draft["confirm_id"]}})).json()
                assert twice["result"]["isError"]  # повторно тот же черновик не выполняется

                # Ментору выдали право — видит только своего ученика.
                async with sessions() as db:
                    m = await db.get(User, mentor.id)
                    m.permission_grants = ["assistant_mcp:view"]
                    await db.commit()
                    mentor.permission_grants = ["assistant_mcp:view"]
                mt = await login(mentor)
                call = (await rpc(mt["access_token"], "tools/call",
                                  {"name": "query_metric", "arguments": {"metric": "students",
                                                                         "filters": {"intake_year": 2040}}})).json()
                assert '"value": 1' in call["result"]["content"][0]["text"], call
                mnames = {t["name"] for t in (await rpc(mt["access_token"], "tools/list")).json()["result"]["tools"]}
                assert "platform_api_read" in mnames and "platform_confirm_change" not in mnames  # без права edit

                # Refresh: новый токен, старый refresh повторно — отзывает всё разрешение.
                r1 = await c.post("/api/v1/oauth/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                                                "refresh_token": tokens["refresh_token"]})
                assert r1.status_code == 200
                reuse = await c.post("/api/v1/oauth/token", data={"grant_type": "refresh_token", "client_id": client_id,
                                                                   "refresh_token": tokens["refresh_token"]})
                assert reuse.status_code == 400
                assert (await rpc(r1.json()["access_token"], "tools/list")).status_code == 401

                # «Отключить» в профиле.
                current["user"] = mentor
                conns = (await c.get("/api/v1/oauth/connections")).json()["connections"]
                assert len(conns) == 1
                assert (await c.delete(f"/api/v1/oauth/connections/{conns[0]['id']}")).status_code == 200
                assert (await rpc(mt["access_token"], "tools/list")).status_code == 401

                async with sessions() as db:
                    audit = (await db.execute(select(OAuthToken).where(OAuthToken.user_id == head.id))).scalars().all()
                    assert audit and all(t.token_hash and len(t.token_hash) == 64 for t in audit)
        finally:
            app.dependency_overrides.clear()
            async with sessions() as db:
                from app.models.assistant import AssistantAction

                ids = [u.id for u in (await db.execute(select(User).where(User.name.like(f"%{MARK}")))).scalars()]
                await db.execute(delete(AssistantAction).where(AssistantAction.user_id.in_(ids)))
                await db.execute(delete(OAuthClient).where(OAuthClient.client_name.like(f"%{MARK}")))
                await db.execute(delete(Student).where(Student.full_name.like(f"%{MARK}")))
                await db.execute(delete(User).where(User.name.like(f"%{MARK}")))
                await db.commit()
            await sql_tool.ro_engine().dispose()
            await engine.dispose()

    asyncio.run(scenario())
