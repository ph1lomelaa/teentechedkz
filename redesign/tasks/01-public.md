# Задание 01 · Публичные экраны

Кадры: [`figma-frames.md` → «01 · Публичные»](../figma-frames.md) — десктоп и телефон (страница `174:273`).
Чек-лист: [`registry/public.md`](../registry/public.md).

| Адрес | Файл | Кадры |
|---|---|---|
| `/` | `pages/LandingPage.tsx` | 01 Лендинг для сотрудников |
| `/student`, `/for-students` | `pages/StudentLandingPage.tsx` | 02 Лендинг для учеников |
| `/login` (+ забыли пароль, восстановление) | `pages/LoginPage.tsx` | 03 Вход + «Вход · …», «Восстановление · новый пароль» |
| `/join` | `pages/JoinPage.tsx` | 04 Регистрация + «Регистрация · …» (роль, почта, анкеты ментора/финансиста, закрыта) |
| `/invite/:token` | `pages/InvitePage.tsx` | 05 Приглашение, «Приглашение · задать пароль» |
| `/welcome/:token` | `pages/StudentWelcomePage.tsx` | «Добро пожаловать · приглашение», 06 «ссылка не действует» |
| `/pending` | `pages/PendingApprovalPage.tsx` | «Ожидание проверки» |
| `/change-password` | `pages/ChangePasswordPage.tsx` | без кадра → по форме «Восстановление · новый пароль» |
| `/agreements/sign` | `pages/AgreementSignPage.tsx` | кабинет «99 Подписание регламента» |
| `/oauth/authorize` | `pages/oauth/*` | без кадра → как карточка входа (окно согласия Claude/MCP) |
| `/app`, `*` | `App.tsx` | без кадра → простая страница ошибки в стиле входа |

Важно:
- вход через Google, «забыли пароль», ошибки (неверный пароль, почты нет, аккаунт Google),
  загрузка — все состояния на месте;
- `/join`: все варианты ролей и анкеты, проверки полей, состояние «регистрация закрыта»;
- тексты согласий и ссылки на документы — не менять по смыслу.

Проверка: `npm run redesign:check -- --route /login` и т.д. по каждому адресу, затем полная.
Отчёт → `redesign/reports/01-public.md`, отметка в `PROGRESS.md`, дальше задание 02.
