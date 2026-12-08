"""Стенд для переноса редизайна: аккаунты всех ролей и данные на каждом экране.

Только локальная база tte_seed. Собирает вместе готовые демо-наборы:

* app.core.seed_demo (через seed_admission_demo) — админ, МЗК, академ-хед, два ментора,
  ученица «Асель Демо» с roadmap, задачами, обращением, вузами, возвратами, ОКК, отметками;
* seed_admission_demo — страны, вузы, заявки, admission-доступы;
* app.core.seed_portal_demo — вузы каталога и шаблон дорожной карты;
* app.core.seed_portfolio_demo — Portfolio UP: ментор портфолио и три ученика во всех состояниях;
* финансист demo.finance@teenteched.kz;
* seed_finance_demo — 55 учеников «[ТЕСТ] Фин» с договорами, графиками, оплатами, офферами.

    DATABASE_URL=postgresql+asyncpg://$(whoami)@127.0.0.1:5432/tte_seed ENVIRONMENT=development \\
    PYTHONPATH=.:backend .venv/bin/python backend/scripts/seed_redesign_stand.py

Повторный запуск не плодит дублей (каждый набор идемпотентен).
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT, ROOT / "backend"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

FINANCE_EMAIL = "demo.finance@teenteched.kz"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _ensure_finance_user() -> None:
    from sqlalchemy import select

    from app.core.database import AsyncSessionLocal
    from app.core.security import hash_password
    from app.core.seed_demo import DEMO_PASSWORD
    from app.models.user import User, UserRole

    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == FINANCE_EMAIL))).scalar_one_or_none()
        if user is None:
            db.add(User(name="Демо Финансист", email=FINANCE_EMAIL, role=UserRole.finance_manager,
                        hashed_password=hash_password(DEMO_PASSWORD), is_active=True,
                        must_change_password=False))
            await db.commit()


async def main() -> None:
    admission = _load("seed_admission_demo")
    admission.check_target()  # tte_seed на localhost, иначе выход без записи

    await admission.main()

    from app.core import seed_portal_demo, seed_portfolio_demo
    await seed_portal_demo.run()

    # Локально MinIO обычно нет: сертификат в Portfolio UP тогда записывается
    # без файла (в списке виден, скачать нельзя — для вида экрана этого хватает).
    real_upload = seed_portfolio_demo.minio_upload

    async def upload_or_stub(**kw):
        try:
            return await real_upload(**kw)
        except Exception:  # noqa: BLE001
            return f"seed-stub/{kw['student_id']}/{kw['filename']}"

    seed_portfolio_demo.minio_upload = upload_or_stub
    await seed_portfolio_demo.seed()
    await _ensure_finance_user()
    await _load("seed_finance_demo").main()

    print("Стенд редизайна готов.")


if __name__ == "__main__":
    asyncio.run(main())
