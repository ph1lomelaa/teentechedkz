# Ход переноса редизайна

Codex ведёт этот файл сам: `[x]` — экран переделан, сверка по его адресу чистая, проверен вживую
(1440 и 390 — тема везде одна, светлая). Новая сессия начинает с первого `[ ]`.

Текущее задание: **02 · CRM** (00 и 01 закрыты 09.12.2026, отчёты в `reports/00-foundation.md` и
`reports/01-public.md`)

Подтверждено владельцем 09.12.2026: весь редизайн — только светлая тема (CRM, кабинет сотрудника,
кабинет ученика); переключатель темы убрать во всех трёх оболочках, объяснение в
`fingerprint/allowed-removals.json`.

Визуальная проверка делается скиллом browser-automation (стенд scripts/dev-seed.sh) + Figma
get_screenshot/get_design_context по redesign/figma-frames.md, используется как выборочная проверка
по разделам, не как поэкранная блокировка перед каждым шагом.

## 00 · Основа — закрыто 09.12.2026

- [x] Токены (цвета, радиусы, шрифты) по «00 · Дизайн-система» — цвета/радиусы/шрифты сверены с
  узлами 321:712 и 321:762 напрямую через Figma MCP (точное совпадение HEX и шрифтов Inter/Manrope/
  IBM Plex Mono); радиусы `ctl` 6px, `panel`/`card` 8px
- [x] Общие компоненты `components/ui/*` и `ui/primitives/*` — радиусы и цвета через токены;
  `Pill`/`StatusPill` переведены на `rounded-md` (тег-статус, не «пилюля»); из таблиц убран `:has()`
  (старые Safari); из `AppButton` убран декоративный hover-подъём/тень; дополнительно убраны
  такие же самодельные «пилюли»-статусы (`rounded-full` → `rounded-md`) и крупные карточки-плитки
  (`rounded-2xl`/`rounded-3xl` → `rounded-card`), обойденные напрямую в страницах: NoteDetailPage,
  StudentCardPage, NotesPage, PortalMeetingsPage, PortalNotesPage, PortalQuestionnairesPage,
  WorkspaceQuestionnairesPage, NoteSessionPage, AgreementSignPage, AssistantPage, WorkspaceNotesPage
- [x] Оболочка CRM — `components/shared/Layout.tsx` (светлая тема без переключателя, тёмный сайдбар,
  нижнее меню телефона по кадру 333:44)
- [x] Оболочка кабинета сотрудника — `layouts/WorkspaceLayout.tsx` (светлая тема, группы навигации
  с заголовками)
- [x] Оболочка кабинета ученика — `components/portal/StudentPortalLayout.tsx` (светлая тема без
  переключателя)
- [x] Проверки + `reports/00-foundation.md` — tsc/lint/725 тестов/`npm run build` зелёные,
  `redesign:check` — «Всё на месте» (12 объяснённых: переключатель темы во всех трёх оболочках)

## 01 · Публичные экраны — закрыто 09.12.2026

- [x] `/` — лендинг для сотрудников перестроен по кадру 55:11 (светлая тема, hero с жёлтым
  акцентом-маркером, карточки возможностей, шаги, блоки «для кого», футер); сам канбан-макет
  продукта в hero и бегущая строка университетов оставлены как есть (это не кадр из Figma, а
  собственная демонстрация продукта) — просто переведены в светлую палитру
- [x] `/login` (+ забыли пароль, восстановление) — `AuthShell` и формы переведены на точные цвета
  узла 127:117 (`#FBF8EF`/`#FFFCF4`/`#DED6C5`/`#29261E`/`#5E5645`), алерты (нет аккаунта/вход через
  Google/ошибка) и блок «Забыли пароль» были на белом-по-тёмному — переведены на светлые эквиваленты
- [x] `/student`, `/for-students` — лендинг для учеников перестроен по кадру 174:2, тот же приём
- [x] `/join` — уже был в светлой теме (проп `light` у `AuthShell`), не трогали
- [x] `/invite/:token` — уже был в токенах `auth-*`, только поправлен общий `.auth-secondary-button`
  в index.css (был тёмным)
- [x] `/welcome/:token` — перестроен по кадру 331:231 (личное приглашение, зелёная карточка-hero,
  список возможностей, жёлтая карточка «как начать»); текст и структура заголовка/описаний
  сохранены как в коде до переноса (сверка `redesign:check` — расхождений нет)
- [x] `/pending` — тёмный сайдбар оставлен как элемент стиля (решение владельца: тёмный сайдбар —
  не тема содержимого), контент на `p-*` токенах уже был светлым; `useTheme()`/`data-theme={theme}`
  убраны, захардкожено `data-theme="light"`, как в трёх основных оболочках
- [x] `/change-password` — уже светлый (`auth-*` токены), ошибка переведена на `red-50/red-700`
- [x] `/agreements/sign` — перестроен из тёмного `AuthShell`-экрана (документ, чек-лист,
  превью-модалка) на светлые цвета; сама модалка-лайтбокс превью документа оставлена тёмной
  (оверлей поверх страницы — обычный паттерн, не содержимое страницы)
- [x] `/oauth/authorize` — ошибка/кнопка «Отказать»/иконки переведены на светлые эквиваленты
- [x] `/app`, `*` — это редиректы (`RootRedirect`/`Navigate`), не экраны; отдельной вёрстки нет

- [x] Проверки + `reports/01-public.md` — tsc/lint/725 тестов/`npm run build` зелёные,
  `redesign:check` — «Всё на месте» (12 объяснённых), визуально проверено `browser-automation`
  на `/login`, `/student`, `/`

## 02 · CRM


**2.1 Обзор и ученики**

- [ ] `/dashboard`
- [ ] `/students`
- [ ] `/students/distribution`
- [ ] `/students/new`
- [ ] `/students/:id`
- [ ] `/at-risk`, `/migration-conflicts`
- [ ] `/my-students`
- [ ] `/settings/access-requests`

**2.2 Работа**

- [ ] `/activities`
- [ ] `/notes`
- [ ] `/notes/session/:id`
- [ ] `/notes/:id`
- [ ] `/mentor-tasks`

**2.3 Общение**

- [ ] `/telegram-inbox`
- [ ] `/telegram-inbox/:chatId`
- [ ] `/status-inbox`
- [ ] `/complaints`
- [ ] `/assistant`

**2.4 Финансы**

- [ ] `/finances`
- [ ] `/finance`
- [ ] `/acts`
- [ ] `/finance/contracts`
- [ ] `/finance/contracts/:contractId`
- [ ] `/finance/review`
- [ ] `/finance/reports`
- [ ] `/finance/settings`
- [ ] `/finance/payments` — переадресация на `/finance?open=…` (вид не нужен, поведение сохранить)
- [ ] `/refund-cases`

**2.5 Справочники**

- [ ] `/universities`, `/universities/:id`
- [ ] `/countries`, `/countries/:id`
- [ ] `/knowledge-base`
- [ ] `/roadmap-templates`

**2.6 Команда и администрация**

- [ ] `/checkins`
- [ ] `/mzk-quality`
- [ ] `/mentor-rewards`
- [ ] `/agreements`
- [ ] `/settings/users`
- [ ] `/settings/permissions`
- [x] `/statistics` — не делать (решение владельца)

**Проверка по секции**


- [ ] Проверки + `reports/02-crm.md`

## 03 · Кабинет сотрудника (`/workspace/*`)


**3.1 Главная, ученики, roadmap, Portfolio UP**

- [ ] `/workspace`
- [ ] `/workspace/my-day`
- [ ] `/workspace/students`
- [ ] `/workspace/students/:studentId`
- [ ] `/workspace/questionnaires`
- [ ] `/workspace/roadmap`
- [ ] `/workspace/activities`
- [ ] `/workspace/activities/pick`
- [ ] `/workspace/activities/participations/:participationId`

**3.2 Задачи**

- [ ] `/workspace/tasks`
- [ ] `/workspace/review`
- [ ] `/workspace/mentor-tasks`
- [ ] `/workspace/my-tasks`
- [ ] `/workspace/status`

**3.3 Встречи**

- [ ] `/workspace/meetings`
- [ ] `/workspace/meetings/session/:id`
- [ ] `/workspace/meetings/notes/:id`
- [ ] `/workspace/notes`

**3.4 Общение**

- [ ] `/workspace/chat`
- [ ] `/workspace/complaints`
- [ ] `/workspace/assistant`
- [ ] `/workspace/notifications`

**3.5 Материалы, документы, профиль**

- [ ] `/workspace/countries`, `/workspace/countries/:id`
- [ ] `/workspace/universities`, `/workspace/universities/:id`
- [ ] `/workspace/documents`
- [ ] `/workspace/acts`
- [ ] `/workspace/agreements`
- [ ] `/workspace/my-rewards`
- [ ] `/workspace/profile`

**3.6 Только руководитель**

- [ ] `/workspace/checkins`
- [ ] `/workspace/refund-cases`
- [ ] `/workspace/mzk-quality`
- [ ] `/workspace/mentor-rewards`
- [ ] `/workspace/security-incidents`

**Проверка по секции**


- [ ] Проверки + `reports/03-workspace.md`

## 04 · Кабинет ученика (`/portal/*`)


**4.1 Мой путь**

- [ ] `/portal`
- [ ] `/portal/roadmap`
- [ ] `/portal/questionnaires`
- [ ] `/portal/tasks`

**4.2 Подготовка**

- [ ] `/portal/meetings`
- [ ] `/portal/notes`
- [ ] `/portal/activities`
- [ ] `/portal/activities/:activityId`
- [ ] `/portal/activities/participations/:participationId`
- [ ] `/portal/documents`
- [ ] `/portal/important-notes`

**4.3 Поступление**

- [ ] `/portal/applications`
- [ ] `/portal/shortlist`
- [ ] `/portal/credentials`
- [ ] `/portal/universities`
- [ ] `/portal/universities/:id`
- [ ] `/portal/countries`
- [ ] `/portal/countries/:id`

**4.4 Связь и профиль**

- [ ] `/portal/chat`
- [ ] `/portal/complaints`
- [ ] `/portal/notifications`
- [ ] `/portal/profile`

**Проверка**


- [ ] Проверки + `reports/04-portal.md`

## Финал

- [ ] Полная проверка + `npm run build`
- [ ] `reports/final.md`

## Вопросы владельцу

_(записывать сюда, не останавливаясь; формат: экран — вопрос — что сделано пока)_

- `/` и `/student` (hero) — в макете фото студентов, сейчас продуктовый виджет (канбан/roadmap) —
  настоящих фото нет, выдумывать не стала. Пока: виджет остался, в светлой палитре.
- `/` — блоки «Куда подают наши ученики» (фото стран) и FAQ есть в макете `55:11`, в коде их не было
  и текста для них нет — не придумывала. Пока: не добавлены.
- Несуществующий адрес и ошибка загрузки чанка — в Figma есть кадры 404/«не удалось открыть
  страницу», в коде это тихий редирект/общий `AppErrorBoundary` (логика, не только вид) — не меняла
  поведение, только перекрасила `AppErrorBoundary` в светлую тему. Пока: отдельного 404-экрана нет.

