from pathlib import Path
from uuid import UUID

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Read the repo-root .env regardless of the process CWD. This file lives at
# backend/app/core/config.py, so parents[3] is the repo root for a local run
# (e.g. `uvicorn` launched from backend/). In Docker the repo root is
# bind-mounted to /data (`- .:/data` in docker-compose), so /data/.env is the
# in-container copy. Reading the FILE — not only os.environ — means a code
# reload (uvicorn --reload) re-reads it, so a freshly added key is picked up
# without a full container recreate. os.environ still wins over all of these.
_REPO_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", str(_REPO_ROOT_ENV), "/data/.env"),
        extra="ignore",
    )

    # App
    ENVIRONMENT: str = "development"
    # Доверять заголовку X-Forwarded-For при определении IP клиента (rate-limit).
    # True — когда бэкенд стоит ЗА доверенным прокси (Caddy) и НЕ опубликован в
    # хост напрямую (как в docker-compose.prod.yml — у backend нет ports:). Тогда
    # XFF может выставить только Caddy. Если бэкенд доступен напрямую — ставь
    # False, иначе XFF легко подделать и обойти throttle по IP.
    TRUST_PROXY_HEADERS: bool = True
    FRONTEND_URL: str = "http://localhost:3000"
    ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://tte:tte@localhost:5432/tte_db"

    # Auth
    JWT_SECRET_KEY: str = "change-me-in-production-min-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # Encryption
    PGCRYPTO_KEY: str = "change-me-in-production-min-32-chars"

    # TrustMe cabinet integration (server-side credentials only).
    TRUSTME_BASE_URL: str = "https://trustme.kz"
    TRUSTME_LOGIN: str = ""
    TRUSTME_PASSWORD: SecretStr = SecretStr("")
    # Optional when the account has exactly one company.
    TRUSTME_COMPANY_ID: str = ""
    # Фоновая синхронизация договоров TrustMe с карточками (реестр trustme_documents):
    # новые договоры читаются и привязываются, непривязанные перепроверяются.
    TRUSTME_AUTO_SYNC: bool = True
    TRUSTME_SYNC_MINUTES: int = 30

    # MinIO
    MINIO_ENDPOINT: str = "minio:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET_NAME: str = "teenteched-docs"
    MINIO_USE_SSL: bool = False

    # Redis
    REDIS_URL: str = "redis://redis:6379/0"

    # DB connection pool — sized per web-tier process. With N uvicorn workers,
    # total connections to Postgres ≈ N × (DB_POOL_SIZE + DB_MAX_OVERFLOW),
    # plus the arq worker's own pool — keep the sum comfortably under
    # Postgres's max_connections (default 100).
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 5

    # Telegram — single bot handles mentor commands (private chats only)
    # plus client group ingestion (my_chat_member / group messages)
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_BOT_USERNAME: str = ""
    TELEGRAM_WEBHOOK_URL: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    ENABLE_MEETING_TELEGRAM_NOTIFICATIONS: bool = False
    ENABLE_TELEGRAM_OFF_HOURS_REPLY: bool = True
    # Повтор в тот же чат — не раньше чем через 6 часов: ученик, вернувшийся
    # с новым вопросом, получает ответ снова, а в одной переписке бот не спамит.
    TELEGRAM_OFF_HOURS_REPLY_COOLDOWN_SECONDS: int = 3600 * 6
    # Если сотрудник писал в чат за последние 3 часа, бот молчит: ментор на связи.
    TELEGRAM_OFF_HOURS_STAFF_QUIET_SECONDS: int = 3600 * 3
    TELEGRAM_OFF_HOURS_REPLY_TEXT: str = (
        "Здравствуйте! Наш график работы — с понедельника по пятницу, "
        "с 10:00 до 19:00. Ментор ответит вам в ближайшее рабочее время. "
        "Благодарим за понимание!"
    )

    # Notion
    NOTION_API_KEY: str = ""
    NOTION_DATABASE_ID: str = ""
    NOTION_SYNC_INTERVAL_SECONDS: int = 3600
    # Быстрый проход: только страницы, изменённые с прошлого раза. Нужен, чтобы
    # правка денег в Notion доходила до бухгалтера за 1–2 минуты, а не за час.
    NOTION_QUICK_SYNC_SECONDS: int = 60
    # Enable only after a production dry run and a checked backup.
    ENABLE_NOTION_PIPELINE_APPLY: bool = False
    # Менторы из Notion (Lead-Mentor, Mentors, МЗК) добавляются в команду ученика.
    # Только добавление: снятых на портале не возвращает, никого не снимает.
    ENABLE_NOTION_ASSIGNMENT_IMPORT: bool = False
    # Ученики раньше этого набора уже поступили — их команды из Notion не трогаем.
    NOTION_ASSIGNMENT_MIN_INTAKE_YEAR: int = 2026
    # Verified profile/work-status synchronization; enable after production dry-run.
    ENABLE_NOTION_FIELD_SYNC: bool = False
    # Validates queued work without mutating CRM or Notion. Keep true until
    # production dry-run results have been reviewed.
    NOTION_FIELD_SYNC_DRY_RUN: bool = True
    # Optional pilot allowlist. An empty list processes all linked students.
    NOTION_FIELD_SYNC_STUDENT_IDS: list[UUID] = []
    # Создание страницы в Notion для студента платформы без связи, когда у него
    # появился статус (не «Без статуса»). Перед созданием ищется похожая строка —
    # при находке страница не создаётся, а студент ждёт ручной привязки.
    ENABLE_NOTION_CREATE_PAGES: bool = False
    # Страница создаётся, когда статус поставил СОТРУДНИК (статус из договора или
    # скрипта не считается). Дата (ISO) ограничивает только перенос назначений
    # МЗК в Notion: старые расхождения массово не перезаписываются.
    NOTION_CREATE_PAGES_SINCE: str = ""
    NOTION_CREATE_PAGES_STUDENT_IDS: list[UUID] = []
    # Шаблон базы Notion, который применяется к новой странице (пусто — без шаблона).
    NOTION_CREATE_PAGES_TEMPLATE_ID: str = ""

    # Google Sheets — автосинк анкет: либо JSON одной строкой, либо путь к файлу ключа
    GOOGLE_SERVICE_ACCOUNT_JSON: str = ""
    GOOGLE_SERVICE_ACCOUNT_FILE: str = ""
    SHEETS_SYNC_INTERVAL_SECONDS: int = 300
    # Создание карточек из Google Forms ждёт INTAKE_AUTO_CREATE_WAIT_MINUTES и успешной
    # синхронизации обеих форм плюс Notion. Включать отдельно после dry-run.
    ENABLE_INTAKE_AUTO_CREATE: bool = False
    # Автопривязка анкет к CRM допустима только для единственного сильного
    # совпадения по имени; совпадения только по телефону остаются на проверку.
    ENABLE_INTAKE_AUTO_LINK: bool = False
    # Сколько ждать после появления/правки анкеты перед автосозданием карточки.
    INTAKE_AUTO_CREATE_WAIT_MINUTES: int = 60

    # AI / transcription
    DEEPGRAM_API_KEY: str = ""
    OPENAI_API_KEY: str = ""
    # Конспекты, разбор Telegram и прочие ИИ-функции платформы. gpt-4o-mini отключают 14.01.2027.
    OPENAI_MODEL: str = "gpt-6-luna"
    OPENAI_REASONING: str = "low"
    ANTHROPIC_API_KEY: str = ""

    # ИИ-ассистент платформы (план 30.11.2026). Выключен по умолчанию. В проде
    # не включать до заключения юриста по закону РК о ПДн (docs/ASSISTANT_LEGAL.md).
    AI_ASSISTANT_ENABLED: bool = False
    # Модель ответов. 04.12.2026 решение: Terra — Luna при 18 инструментах путала путь
    # (~$0.005 за вопрос, в бюджет $10 входит 1000+ вопросов). Luna — сводки и конспекты.
    AI_ASSISTANT_MODEL: str = "gpt-6.1-terra"
    # Глубина рассуждений модели ответов (none|minimal|low|medium); пусто — по умолчанию модели.
    AI_ASSISTANT_REASONING: str = "low"
    # Дешёвая модель для простых вопросов (режим small). Пусто — всё идёт моделью ответов.
    AI_ASSISTANT_SMALL_MODEL: str = ""
    # Глубина рассуждений дешёвой модели (none|minimal|low|medium); пусто — по умолчанию модели.
    AI_ASSISTANT_SMALL_REASONING: str = "low"
    AI_ASSISTANT_SMALL_MAX_STEPS: int = 4
    # Переотвечать старшей моделью при признаках неудачи дешёвой.
    AI_ASSISTANT_CASCADE_ENABLED: bool = True
    # Модель повторной попытки, когда проверка ответа нашла проблему (v2, этап 4). Пусто — AI_ASSISTANT_MODEL.
    AI_ASSISTANT_FALLBACK_MODEL: str = ""
    # Таблица под ответом — только когда строк не меньше этого числа; короче — обычный текст и список, как в чате.
    AI_ASSISTANT_TABLE_MIN_ROWS: int = 6
    # Модель для map-шага сводок по чатам и встречам.
    AI_ASSISTANT_DIGEST_MODEL: str = "gpt-6-luna"
    AI_ASSISTANT_EMBEDDING_MODEL: str = "text-embedding-3-small"
    # Похожие примеры из библиотеки (assistant_examples) в промпте режима small.
    AI_ASSISTANT_EXAMPLES_ENABLED: bool = True
    # Векторный поиск по транскриптам, конспектам и Telegram (нужен pgvector).
    AI_ASSISTANT_VECTOR_ENABLED: bool = False
    AI_ASSISTANT_MAX_STEPS: int = 12
    # Вопросов в час по ролям; роли без записи получают "default".
    AI_ASSISTANT_RATE_LIMITS: dict[str, int] = {
        "admin": 200, "academic_head": 200,
        "mzk_manager": 100, "finance_manager": 100,
        "mentor": 50, "default": 50,
    }
    AI_ASSISTANT_DAILY_TOKENS_PER_USER: int = 300_000
    # 0 — без месячного потолка. При 80% — уведомление админу, при 100% — стоп для всех, кроме admin.
    AI_ASSISTANT_MONTHLY_BUDGET_USD: float = 10.0
    # Цены за 1M токенов (USD): {"model": {"in": .., "cached": .., "out": ..}}.
    # Пусто — стоимость не считается и месячный бюджет не срабатывает.
    # Без цен месячный лимит не считается (так было на проде до 04.12.2026).
    # developers.openai.com/api/docs/pricing, сверено 30.11.2026.
    AI_ASSISTANT_PRICES: dict[str, dict[str, float]] = {
        "gpt-6-luna": {"in": 0.10, "cached": 0.01, "out": 0.50},
        "gpt-6.1-terra": {"in": 1.00, "cached": 0.05, "out": 5.00},
        "text-embedding-3-small": {"in": 0.02, "out": 0.0},
    }
    # Тексты Telegram-чатов доступны ассистенту только при включённом флаге.
    AI_ASSISTANT_TELEGRAM_CONTENT_ENABLED: bool = False
    # Кто может выгружать результаты в Excel/CSV.
    AI_ASSISTANT_EXPORT_ROLES: list[str] = ["admin", "academic_head", "finance_manager"]
    AI_ASSISTANT_EXPORTS_PER_DAY: int = 20
    AI_ASSISTANT_EXPORT_TTL_MINUTES: int = 60
    AI_ASSISTANT_EXPORT_MAX_ROWS: int = 50_000
    # Действия с подтверждением (Этап 2).
    AI_ASSISTANT_ACTIONS_ENABLED: bool = False
    # Подключение под ролью tte_assistant_ro (только SELECT по схеме assistant).
    # Пусто — run_sql и export_to_excel недоступны.
    ASSISTANT_DATABASE_URL: str = ""
    # Пароль роли tte_assistant_ro, миграция 149 ставит его при создании роли.
    ASSISTANT_DB_PASSWORD: str = ""
    # MCP: Claude (claude.ai, Claude Desktop) читает платформу от имени сотрудника — /api/v1/mcp, вход через
    # OAuth платформы. Данные уходят в Anthropic без псевдонимов: включать только после заключения юриста.
    MCP_ENABLED: bool = False
    # Публичный адрес сайта (https://teenteched.kz); пусто — FRONTEND_URL.
    MCP_PUBLIC_URL: str = ""
    MCP_ACCESS_TOKEN_MINUTES: int = 60
    MCP_REFRESH_TOKEN_DAYS: int = 30
    MCP_CALLS_PER_MINUTE: int = 30

    # Observability — Sentry. Пусто => выключено (в dev обычно и не нужно).
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0

    # Payment notifications
    ENABLE_PAYMENT_NOTIFICATIONS: bool = True
    PAYMENT_NOTIFICATION_INTERVAL_SECONDS: int = 3600 * 6  # 6 hours
    PAYMENT_DUE_LOOK_AHEAD_DAYS: int = 14

    # Task urgency notifications (ОС 30/07, Блок B): >72ч просрочки — существенное
    # нарушение (Прил. № 3, п. 3.4), уходит Академ Хэду и МЗК, не тихой плашкой ментору.
    ENABLE_TASK_URGENCY_NOTIFICATIONS: bool = True
    TASK_URGENCY_NOTIFICATION_INTERVAL_SECONDS: int = 3600 * 3  # 3 hours

    # Agreement signature gate (ОС 30/07, Блок C): без подписи regламента ментор
    # не может начать работу. Самое рискованное место плана — ошибка в условии
    # блокирует вход всем менторам. Флаг позволяет выключить без деплоя.
    ENABLE_AGREEMENT_GATE: bool = False

    # Complaint SLA notifications (ОС 30/07, Блок D)
    ENABLE_COMPLAINT_SLA_NOTIFICATIONS: bool = True
    COMPLAINT_SLA_CHECK_INTERVAL_SECONDS: int = 3600  # 1 hour — SLA окно всего 24ч
    ENABLE_MZK_QUALITY_SCORE: bool = True

    # Часовой пояс компании: и SLA задач, и чекины считают «сутки» и «10 утра»
    # по нему, а не по UTC сервера — иначе рабочий день разъезжается со сменой
    # календарной даты.
    COMPANY_TIMEZONE: str = "Asia/Almaty"
    COMPANY_WORKDAY_START_HOUR: int = 10
    COMPANY_WORKDAY_END_HOUR: int = 19

    # SLA задач менторов (регламент менторов, раздел 6). Просрочка фиксируется
    # санкцией по ступеням, суммы берутся из reward_rules.
    ENABLE_TASK_SLA: bool = True
    TASK_SLA_DEFAULT_HOURS: int = 24
    TASK_SLA_CHECK_INTERVAL_SECONDS: int = 900  # 15 минут
    TASK_SLA_REMINDER_HOURS_BEFORE: int = 4
    # Ступени санкций за просрочку: 1-е нарушение за календарный месяц —
    # жёлтый, 2-е — оранжевый, 3-е и далее — красный.
    TASK_SLA_PENALTY_LADDER: str = "yellow,orange,red"

    # Очистка сессий конспектов: пустые попытки удаляются через сутки,
    # активные записи без сигнала от страницы становятся «прерванными».
    ENABLE_NOTE_SESSION_CLEANUP: bool = True
    NOTE_SESSION_CLEANUP_INTERVAL_SECONDS: int = 900  # 15 минут

    # Бот, который заходит во встречу (Zoom / Meet / Teams) и пишет её для
    # конспекта. Провайдер — Attendee на нашем сервере; mock — имитация для
    # разработки и e2e без Zoom и без Attendee. Развёртывание — attendee/README.md
    MEETING_BOT_ENABLED: bool = False
    MEETING_BOT_PROVIDER: str = "attendee"  # attendee | mock
    MEETING_BOT_NAME: str = "TeenTechEd"
    MEETING_BOT_CHAT_MESSAGE: str = "Идёт запись встречи для конспекта TeenTechEd."
    # Публичный адрес API для вебхуков провайдера (https). Пусто — берём FRONTEND_URL:
    # в проде фронт и /api на одном домене.
    PUBLIC_API_BASE_URL: str = ""
    ATTENDEE_API_URL: str = ""  # например https://attendee.teenteched.kz
    ATTENDEE_API_KEY: str = ""
    ATTENDEE_WEBHOOK_SECRET: str = ""  # base64, из Settings → Webhooks в Attendee
    # Zoom: Client ID нужен только для ссылки авторизации. Client Secret
    # хранится в Attendee — нашему бэкенду он не нужен.
    ZOOM_CLIENT_ID: str = ""
    ZOOM_REDIRECT_URI: str = ""  # https://teenteched.kz/api/v1/integrations/zoom/callback
    # Как бот заходит в Zoom (правила Zoom для Meeting SDK, с 02.03.2026):
    #   off     — не заходит; Zoom-ссылки отклоняем сразу и ведём в Google Meet.
    #   company — встречи корпоративного Zoom-аккаунта, в котором создано наше
    #             приложение. Проверка Zoom и OBF не нужны: неопубликованное
    #             приложение пускают во встречи любого пользователя своего
    #             аккаунта. Менторы проводят встречи из выданных им учёток.
    #   obf     — любые встречи (личные аккаунты менторов): только после
    #             одобрения приложения Zoom; ментор подключает Zoom в профиле,
    #             бот входит по OBF-токену и ждёт, пока ментор зайдёт.
    ZOOM_BOT_MODE: str = "off"
    # Проверка качества текста: пока False — только считаем показатели (режим
    # наблюдения), «Запись неполная» ставим лишь при обрыве и пустом тексте.
    NOTE_QUALITY_ENFORCE: bool = False
    MEETING_BOT_WATCHDOG_INTERVAL_SECONDS: int = 60

    # Ежедневный чекин сотрудников (менторы и МЗК).
    ENABLE_DAILY_CHECKIN: bool = True
    CHECKIN_HOUR: int = 10          # локальное время сотрудника (по умолчанию COMPANY_TIMEZONE)
    CHECKIN_MINUTE: int = 0
    CHECKIN_GRACE_MINUTES: int = 30  # позже — late, после закрытия окна — missed
    CHECKIN_WINDOW_MINUTES: int = 240  # окно, после которого ставится missed
    CHECKIN_REMINDER_LEAD_MINUTES: int = 10  # напоминание «через 10 минут отметка»
    # Минута, а не 10: иначе напоминание «за 10 минут» может прийти к самой отметке.
    CHECKIN_CHECK_INTERVAL_SECONDS: int = 60

    # First admin seed
    # Вход через Google. Пустая строка = способ выключен: /auth/google отвечает
    # 503, кнопка на экране входа не рисуется. Забывший пароль может войти
    # через Google или запросить ссылку на почту (SMTP ниже).
    GOOGLE_OAUTH_CLIENT_ID: str = ""

    # Почта (SMTP) — пока только для ссылки «Забыли пароль?». Пустой SMTP_HOST
    # = отправка выключена, /auth/password-reset отвечает 503. Порт 465 —
    # SSL сразу, остальные — STARTTLS. SMTP_FROM пусто → берём SMTP_USERNAME.
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USE_SSL: bool = False
    # Только для локального приёмника писем без TLS; в проде всегда True.
    SMTP_STARTTLS: bool = True
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    SMTP_FROM_NAME: str = "TeenTechEd"
    SMTP_REPLY_TO: str = ""
    # Письмо бухгалтеру о каждой правке денег (одно на договор). Шлётся, только
    # если почта настроена (SMTP_HOST и SMTP_FROM).
    FINANCE_EMAIL_NOTIFICATIONS: bool = False
    # Строка графика «после оффера»: срок = дата оффера + столько дней.
    FINANCE_AFTER_OFFER_DAYS: int = 5
    # 16.11.2026: отметка оффера срок оплаты не ставит — оффер просто отмечается
    # (колокольчик, письмо, списки). true — срок = день оффера + FINANCE_AFTER_OFFER_DAYS.
    FINANCE_OFFER_DEADLINE: bool = False
    # Режим «только просмотр» (решение 15.11.2026): финансист ничего не вносит,
    # только смотрит и отмечает «Просмотрено»; «кто должен» — только из Notion
    # (остаток и дата). Кнопки ввода скрыты, код сохранён. false — полный режим.
    FINANCE_VIEW_ONLY: bool = True
    # Регламент по долгам (задание 8): дни просрочки.
    FINANCE_DEBT_REMIND_DAYS: int = 1       # МЗК получает напоминание
    FINANCE_DEBT_MZK_SILENT_DAYS: int = 7   # без ответа МЗК — сигнал финансисту
    FINANCE_DEBT_FINANCE_DAYS: int = 30     # долг ведёт финансист
    FINANCE_DEBT_HEAD_DAYS: int = 60        # колокольчик руководителю
    # Сколько живёт ссылка из письма «Забыли пароль?».
    PASSWORD_RESET_TTL_HOURS: int = 2

    # Код в ссылке /join?code=... , по которому ментор попадает в систему сразу,
    # без очереди. Пустая строка = код выключен и любой ментор ждёт админа.
    # Менторам сопоставлять нечего: карточки-сущности у них нет, ментор — это
    # просто User(role=mentor). Код здесь заменяет то, чем для студента служит
    # совпадение телефона с карточкой.
    JOIN_MENTOR_CODE: str = ""

    FIRST_ADMIN_EMAIL: str = "admin@teenteched.kz"
    FIRST_ADMIN_PASSWORD: str = "Admin1234!"

    @model_validator(mode="after")
    def _forbid_mock_bot_in_production(self) -> "Settings":
        # Mock-провайдер принимает вебхук с подписью "mock" — в проде это
        # дверь для поддельных событий записи. Лучше не стартовать вовсе.
        if self.ZOOM_BOT_MODE not in ("off", "company", "obf"):
            raise ValueError("ZOOM_BOT_MODE: допустимо off | company | obf")
        if self.ENVIRONMENT == "production" and self.MEETING_BOT_PROVIDER == "mock":
            raise ValueError("MEETING_BOT_PROVIDER=mock запрещён при ENVIRONMENT=production")
        return self

    @property
    def cors_origins(self) -> list[str]:
        origins = {o.strip() for o in self.ALLOWED_ORIGINS.split(",") if o.strip()}
        if self.ENVIRONMENT != "production":
            origins.update(
                {
                    "http://localhost:3000",
                    "http://127.0.0.1:3000",
                    "http://localhost:5173",
                    "http://127.0.0.1:5173",
                    "http://localhost:5174",
                    "http://127.0.0.1:5174",
                }
            )
        return sorted(origins)


settings = Settings()
