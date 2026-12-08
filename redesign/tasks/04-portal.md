# Задание 04 · Кабинет ученика (`/portal/*`)

Кадры: [`figma-frames.md` → «04 · Кабинет ученика»](../figma-frames.md) (страница `535:49`, имена
«Ученик V2 / …») + мобильные «Ученик · моб» (страница `569:49`). Чек-лист:
[`registry/portal.md`](../registry/portal.md). **Только светлая тема.** Схема экрана: «путь + следующий шаг».
Файлы — `frontend/src/pages/portal/…`, оболочка — `components/portal/StudentPortalLayout.tsx`.

## 4.1 Мой путь

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/portal` | `PortalHomePage.tsx` | 01 Главная `552:2616`, 01b без встреч и Portfolio UP `552:2848` |
| `/portal/roadmap` | `PortalRoadmapPage.tsx` | 02 Roadmap `550:2558` |
| `/portal/questionnaires` | `PortalQuestionnairesPage.tsx` | 02b Анкеты `550:2833`, 02c Заполнение `550:3037` |
| `/portal/tasks` | `PortalTasksPage.tsx` | 03 Задачи `551:2752` |

## 4.2 Подготовка

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/portal/meetings` | `PortalMeetingsPage.tsx` | 04 Предстоящие `539:442` |
| `/portal/notes` | `PortalNotesPage.tsx` | 05 Прошедшие и конспекты `539:616`, 05b Конспект `552:3057` |
| `/portal/activities` | `pages/ActivitiesPage.tsx` (общий, режим ученика) | 06 `555:2897`, 06b Каталог `555:3163`, 06d Прошлая активность `555:3575` |
| `/portal/activities/:activityId` | `PortalActivityDetailPage.tsx` | 07 Активность `539:1014` |
| `/portal/activities/participations/:participationId` | `pages/ParticipationDetailPage.tsx` (общий) | 06c План участия `555:3363` |
| `/portal/documents` | `PortalDocumentsPage.tsx` | 08 Документы `541:900` |
| `/portal/important-notes` | `PortalImportantNotesPage.tsx` | 09 Заметки ментора `541:1089` |

## 4.3 Поступление

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/portal/applications` | `PortalApplicationsPage.tsx` | 10 Заявки `541:1232` |
| `/portal/shortlist` | `PortalShortlistPage.tsx` | 11 Избранные `541:1457` |
| `/portal/credentials` | `PortalCredentialsPage.tsx` | 12 Доступы `541:1630` |
| `/portal/universities` | `PortalUniversitiesPage.tsx` | 13 Все вузы `549:2560` |
| `/portal/universities/:id` | `PortalUniversityDetailPage.tsx` | 14 Вуз `549:4782` |
| `/portal/countries` | `PortalCountriesPage.tsx` | 13c Страны `650:11350` |
| `/portal/countries/:id` | `PortalCountryDetailPage.tsx` | 15 Страна `549:4063`, 16 без вузов `549:4441` |

Страны и вузы — цепочка общих компонентов `components/shared/CountriesCatalog.tsx` → `CountryDetail.tsx`
→ вуз (те же используются в CRM и кабинете — после правки проверить и там).

## 4.4 Связь и профиль

| Адрес | Файл | Кадры (узел) |
|---|---|---|
| `/portal/chat` | `PortalChatPage.tsx` | 17 Чат `544:1908`, 17b Telegram-группа `553:2772` |
| `/portal/complaints` | `PortalComplaintsPage.tsx` | 18 Обращения `544:2108` |
| `/portal/notifications` | `PortalNotificationsPage.tsx` | 19 Уведомления `544:2266` |
| `/portal/profile` | `PortalProfilePage.tsx` | 20 Профиль `551:2558` |

## Проверка

```bash
cd frontend
npm run redesign:check -- --route /portal
npx tsc --noEmit -p . && npm run lint && npx vitest run && npm run redesign:check
```
Вживую: ученица `demo.student@teenteched.kz` (roadmap, задачи, вузы, заявки, доступы, обращение) и `portfolio.preview.student@example.test` (Portfolio UP). Ширина 1440 и 390 —
на телефоне нижнее меню из кадров «Ученик · моб». Отчёт → `redesign/reports/04-portal.md`, отметка в `PROGRESS.md`, затем финальная проверка из README.
