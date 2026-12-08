# Задание 02 · CRM

Кадры: [`figma-frames.md` → «02 · CRM»](../figma-frames.md) (страница `370:3`) + мобильные «CRM · моб»
(страница `569:49`). Чек-лист: [`registry/crm.md`](../registry/crm.md) — по якорю каждой страницы.
Делать **по одной секции** (2.1 … 2.6), после каждой — сверка и отметка в `PROGRESS.md`, без остановки. Файлы — `frontend/src/pages/…`.

## 2.1 Обзор и ученики

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/dashboard` | `DashboardPage.tsx` | 01 Пайплайн `370:36` |
| `/students` | `StudentsListPage.tsx` | 02 Общая база `370:146`, 02c выгрузка в Excel `391:8690` |
| `/students/distribution` | `StudentsDistributionPage.tsx` | 03 `370:239`, 03b `389:7616`, 03c окно «Передать» `389:8128`, 03d `390:8250`, 03e `390:8778` |
| `/students/new` | `NewStudentPage.tsx` | 04 `370:320` |
| `/students/:id` | `StudentCardPage.tsx` (+ `/workspace/students/:id` — тот же компонент) | 05 `370:364`, 05b `370:441`, вкладки 05 · Асель · … (`399:8820` … `646:14761`) |
| `/at-risk`, `/migration-conflicts` | `AtRiskStudentsPage.tsx` | 06 `370:523` |
| `/my-students` | `MyStudentsPage.tsx` | 07 `370:486` |
| `/settings/access-requests` | `SettingsAccessRequestsPage.tsx` + `accessRequests/*` | 39 `370:586` |

Внимание: фильтры общей базы (все варианты, пресеты, сохранённые виды, `?inbox=1`, `?notion=1`),
все столбцы и пресеты выгрузки Excel; карточка ученика — **все** вкладки и блоки (история, приглашение
в кабинет, сверка с Notion — только просмотр, родители и контакты), договоры/акты/допсоглашения,
команда ученика, ответственные.

## 2.2 Работа

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/activities` | `ActivitiesPage.tsx` | 08 `370:620`, 08b `470:8903`, 08c `470:9222`, 08d окно `470:9617` |
| `/notes` | `NotesPage.tsx` | 09 `370:668` |
| `/notes/session/:id` | `NoteSessionPage.tsx` | 10 `370:707` |
| `/notes/:id` | `NoteDetailPage.tsx` | 11 `370:749` |
| `/mentor-tasks` | `MentorTasksPage.tsx` | 33 `370:784` |

## 2.3 Общение

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/telegram-inbox` | `TelegramInboxPage.tsx` | 13 `370:829` |
| `/telegram-inbox/:chatId` | `TelegramChatDetailPage.tsx` | 14 `370:895` |
| `/status-inbox` | `StatusInboxPage.tsx` | 15 `370:936` |
| `/complaints` | `workspace/WorkspaceComplaintsPage.tsx` (общий с кабинетом) | 16 `370:985` |
| `/assistant` | `AssistantPage.tsx` | 24 `370:1023` |

Live-обновления чатов, черновики, разбор переписки ассистентом, подтверждение изменений — сохранить.

## 2.4 Финансы

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/finances` | `FinancesPage.tsx` | 25 Финансовая сводка `370:1609` |
| `/finance` | `finance/FinanceTodayPage.tsx` | 26 Платежи `370:1067` |
| `/acts` | `ActsPage.tsx` (+ `/workspace/acts`) | 27 `370:1111`, 27b `370:1423`, 27c `563:9588`, 27d `565:9462`, 27e `567:9814`, 27f `567:10401`, 27g `565:9739`, 27h `643:10177`, 27i `643:10586` |
| `/finance/contracts` | `finance/FinanceContractsPage.tsx` | без кадра → как 27 вид «Договоры» |
| `/finance/contracts/:contractId` | `finance/FinanceContractPage.tsx` | 28 `370:1276` |
| `/finance/review` | `finance/FinanceReviewPage.tsx` | 29 `370:1310` |
| `/finance/reports` | `finance/FinanceReportsPage.tsx` | 30 `370:1384` |
| `/finance/settings` | `finance/FinanceSettingsPage.tsx` | 31 Настройки писем `370:1544` |
| `/refund-cases` | `workspace/WorkspaceRefundCasesPage.tsx` (общий с кабинетом) | 17 `370:1503` |

**Шаблоны не терять:** договоры, акты (шаги 1–2, предпросмотр), письма (настройки писем, отправка акта),
выгрузки Excel (все пресеты и столбцы), привязка TrustMe, режим «финансист только смотрит».

## 2.5 Справочники

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/universities`, `/universities/:id` | `UniversitiesPage.tsx`, `UniversityDetailPage.tsx` | 18 `370:1709`, 19 `370:1751` |
| `/countries`, `/countries/:id` | `CountriesPage.tsx`, `CountryDetailPage.tsx` | 20 `370:1777`, 21 `370:1867` |
| `/knowledge-base` | `KnowledgeBasePage.tsx` | 22 `370:1894` |
| `/roadmap-templates` | `TemplatesPage.tsx` | 23 `370:1946` (все шаблоны roadmap, этапы, задачи, создание — только админ) |

## 2.6 Команда и администрация

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/checkins` | `CheckinsPage.tsx` | 34 `370:2007` |
| `/mzk-quality` | `MzkQualityPage.tsx` | 35 `370:2053` |
| `/mentor-rewards` | `MentorRewardsPage.tsx` | 36 `370:2078` |
| `/agreements` | `AgreementsPage.tsx` | 37 `370:2105` |
| `/settings/users` | `SettingsUsersPage.tsx` | 38 `370:2135` |
| `/settings/permissions` | `SettingsPermissionsPage.tsx` | 40 `370:2203` |
| `/statistics` | `StatisticsPage.tsx` | **не делать** — убран решением владельца |

## Проверка по секции

```bash
cd frontend
npm run redesign:check -- --route /students    # по каждому адресу секции
npx tsc --noEmit -p . && npm run lint && npx vitest run && npm run redesign:check
```
Роли для проверки вживую (логины — в README): админ, МЗК, академ-хед, ментор, финансист. Тема одна — светлая, 1440/390.
После 2.6 — отчёт → `redesign/reports/02-crm.md`, дальше задание 03.
