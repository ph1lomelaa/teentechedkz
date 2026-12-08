# Задание 03 · Кабинет сотрудника (`/workspace/*`)

Кадры: [`figma-frames.md` → «03 · Кабинет сотрудника»](../figma-frames.md) (страница `474:10053`) +
мобильные «Кабинет · моб» (страница `569:49`). Чек-лист: [`registry/workspace.md`](../registry/workspace.md).
Только светлая тема (переключатель темы не показывать). Файлы — `frontend/src/pages/workspace/…`, если не указано иное.
Многие экраны общие с CRM (тот же компонент) — после правки проверить оба адреса.

## 3.1 Главная, ученики, roadmap, Portfolio UP

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace` | `WorkspaceDashboardPage.tsx` | 01 Главная `474:10055` |
| `/workspace/my-day` | `WorkspaceMyDayPage.tsx` | без кадра — содержимое показать на «Главной» (решение владельца); адрес оставить |
| `/workspace/students` | `WorkspaceStudentsPage.tsx` | 03 `474:10682` |
| `/workspace/students/:studentId` | `WorkspaceStudentDetailPage.tsx` (внутри — общая карточка с CRM) | 04 `474:11017`, 04c Анкеты `492:5325`, 04d редактор `649:9893`, 04e предпросмотр `649:10063` |
| `/workspace/questionnaires` | `WorkspaceQuestionnairesPage.tsx` | как вкладка 04c (решение владельца) |
| `/workspace/roadmap` | `WorkspaceRoadmapPage.tsx` | 05 `474:12060`, 05b редактирование `477:4316` |
| `/workspace/activities` | `pages/ActivitiesPage.tsx` (общий) | 24 пусто `474:14511`, 24a `478:6641`, 24b `478:7099`, 24c `478:7522`, 24d `478:8008` |
| `/workspace/activities/pick` | `ActivityPickPage.tsx` | 25 `474:14714`, «Подбор · …» `474:21922`…`474:22984`, «Portfolio UP · каталог» `474:21738` |
| `/workspace/activities/participations/:participationId` | `pages/ParticipationDetailPage.tsx` | 24e план участия `649:10695` |

## 3.2 Задачи

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace/tasks` | `WorkspaceTasksPage.tsx` | 06 `474:14953` |
| `/workspace/review` | `WorkspaceReviewPage.tsx` | 07 `474:15847` |
| `/workspace/mentor-tasks` | `WorkspaceMentorTasksPage.tsx` | 08 `474:16051` |
| `/workspace/my-tasks` | `WorkspaceMyTasksPage.tsx` | 09 `474:16284` |
| `/workspace/status` | `pages/StatusInboxPage.tsx` (общий) | 35 `474:16454` |

## 3.3 Встречи

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace/meetings` | `WorkspaceMeetingsPage.tsx` | 12 `474:16640`, 17 `474:17620` |
| `/workspace/meetings/session/:id` | `pages/NoteSessionPage.tsx` | 13 `474:17087` |
| `/workspace/meetings/notes/:id` | `pages/NoteDetailPage.tsx` | 14 `474:17334` |
| `/workspace/notes` | `WorkspaceNotesPage.tsx` | как 17 «Прошедшие и конспекты» (решение владельца) |

Ссылки на Google Meet, запись ботом, конспекты, итог прошедшего созвона — сохранить.

## 3.4 Общение

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace/chat` | `WorkspaceChatPage.tsx` | 18 `474:17825`, «внутренний канал» `474:21379`, «просмотр Telegram» `474:21526` |
| `/workspace/complaints` | `WorkspaceComplaintsPage.tsx` | 28 `474:17994` |
| `/workspace/assistant` | `pages/AssistantPage.tsx` (общий) | 19 `474:18217` |
| `/workspace/notifications` | `WorkspaceNotificationsPage.tsx` | 33 `474:18444` |

## 3.5 Материалы, документы, профиль

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace/countries`, `/workspace/countries/:id` | `WorkspaceCountriesPage.tsx`, `WorkspaceCountryDetailPage.tsx` | 20 `478:4849`, 21 `478:5299` |
| `/workspace/universities`, `/workspace/universities/:id` | `WorkspaceUniversitiesPage.tsx`, `WorkspaceUniversityDetailPage.tsx` | 22 `478:5711`, 23 `478:6170` |
| `/workspace/documents` | `WorkspaceDocumentsPage.tsx` | 15 `474:18599` |
| `/workspace/acts` | `pages/ActsPage.tsx` (общий) | 16 `479:5725`, 16b `479:6273` |
| `/workspace/agreements` | `WorkspaceAgreementsPage.tsx` | 27 `474:19878` |
| `/workspace/my-rewards` | `WorkspaceMyRewardsPage.tsx` | 31 `474:20208`, 31b `502:5550` |
| `/workspace/profile` | `WorkspaceProfilePage.tsx` | 34 `474:20377`, 34b Claude подключён `649:10199`, 34c `649:10451` |

## 3.6 Только руководитель

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/workspace/checkins` | `WorkspaceCheckinsPage.tsx` | «Отметки команды» `474:20597` |
| `/workspace/refund-cases` | `WorkspaceRefundCasesPage.tsx` | «Возвраты» `474:20911` |
| `/workspace/mzk-quality` | `WorkspaceMzkQualityPage.tsx` | «Качество МЗК» `474:21085` |
| `/workspace/mentor-rewards` | `WorkspaceMentorRewardsPage.tsx` | «Вознаграждения менторов» `474:21221` |
| `/workspace/security-incidents` | `WorkspaceSecurityIncidentsPage.tsx` | 36 `644:9675`, 36a `645:9728`, 36b `644:9961` |

Различия по ролям (ментор видит своих, академ-хед/МЗК — всех, «Только руководитель» скрыт от
ментора) — сохранить, проверки `can(...)` не трогать.

## Проверка по секции

```bash
cd frontend
npm run redesign:check -- --route /workspace/students
npx tsc --noEmit -p . && npm run lint && npx vitest run && npm run redesign:check
```
Вживую: ментор `demo.mentor@…`, академ-хед `demo.head@…` (видит «Только руководитель»), МЗК; Portfolio UP — `portfolio.preview.mentor@…`. Тема одна — светлая, 1440/390.
Если меняются названия пунктов меню — поправить `backend/app/services/assistant/platform_help.py`.
Отчёт → `redesign/reports/03-workspace.md`, отметка в `PROGRESS.md`, дальше задание 04.
