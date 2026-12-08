import React, { useEffect, useRef, useState } from 'react'
import { AssistantDockProvider } from '@/components/assistant/AssistantDock'
import { Link, useLocation } from 'react-router-dom'
import {
  LayoutDashboard,
  Users,
  DollarSign,
  Settings,
  BookOpen,
  BookText,
  AlertTriangle,
  MessageCircle,
  Route,
  GraduationCap,
  LogOut,
  Menu,
  X,
  Globe,
  BarChart3,
  BookMarked,
  MessageSquareWarning,
  ListChecks,
  Banknote,
  CalendarCheck,
  ListTodo,
  ScrollText,
  Gauge,
  Award,
  ShieldCheck,
  UserPlus,
  CalendarDays,
  FileText,
  Mail,
  Sparkles,
} from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useWsEvent } from '@/lib/ws'
import { accessRequestsApi } from '@/api/accessRequests'
import { financeApi, financeKeys } from '@/api/finance'
import { useAuth } from '@/contexts/AuthContext'
import { filterNavByPermission, type NavPermission } from '@/lib/navPermissions'
import { useLightShellTheme } from '@/components/shared/useLightShellTheme'
import { NotificationsBell } from '@/components/shared/NotificationsBell'
import { ShellSwitcher } from '@/components/shared/ShellSwitcher'
import { FinanceHeaderSearch } from '@/components/finance/HeaderSearch'
import { cn } from '@/lib/utils'
import { useScrollRestoration } from '@/lib/use-scroll-restoration'

interface NavItem {
  label: string
  path: string
  icon: React.ReactNode
  /**
   * Право из реестра, без которого пункт не показывается: тот же ключ, что
   * читает `ProtectedRoute` в `App.tsx`. До этого меню и роуты знали о правах
   * по-разному — пункт прятали, а прямая ссылка продолжала работать.
   *
   * Фильтр добавочный: он стоит поверх уже существующего деления на группы и
   * может только сузить показ, но не расширить.
   */
  permission?: NavPermission
  /**
   * Счётчик рядом с пунктом. Единственный сейчас — очередь заявок: в день
   * массовой регистрации она наполняется, пока админ смотрит в другой раздел,
   * и без числа в меню он про неё просто не вспомнит.
   */
  badge?: NavBadge
  /** Подсвечивать только на самом адресе: «Обзор» финансов — `/finance`, и без
   * этого он горел бы на каждом подразделе `/finance/...`. */
  exact?: boolean
}

type NavBadge = 'access_requests' | 'finance_due_today' | 'finance_overdue' | 'finance_review' | 'finance_today'

const BADGE_LABELS: Record<NavBadge, (n: number) => string> = {
  access_requests: (n) => `${n} ждут одобрения`,
  finance_due_today: (n) => `Срок сегодня: ${n}`,
  finance_overdue: (n) => `Просрочено: ${n}`,
  finance_review: (n) => `Ждут проверки: ${n} (изменения сумм и дат, оплаты без чека)`,
  finance_today: (n) => `Дел на сегодня: ${n} (оплаты со сроком сегодня и офферы, где нужно выставить остаток)`,
}

interface NavGroup {
  group: string
  items: NavItem[]
}

// ИИ-ассистент: тот же экран, что в кабинете (/workspace/assistant). В CRM — для
// админа, МЗК, академ-хеда и финансиста; ментору дубль не показывается.
const ASSISTANT_ITEM: NavItem = { label: 'Ассистент', path: '/assistant', icon: <Sparkles className="w-4 h-4" />, permission: ['assistant', 'view'] }

// Admin, mzk_manager and mentor all see the same CRM surface — the only
// exceptions (Статистика, Настройки, and the import/sync actions living
// inside individual pages) stay admin-only, appended below for admin alone.
const baseNavGroups: NavGroup[] = [
  {
    group: 'МОИ ДАННЫЕ',
    items: [
      // Ассистент — первым пунктом меню (30.11.2026).
      ASSISTANT_ITEM,
      { label: 'Обзор', path: '/dashboard', icon: <LayoutDashboard className="w-4 h-4" />, permission: ['students', 'view'] },
      { label: 'Мои студенты', path: '/my-students', icon: <BookOpen className="w-4 h-4" />, permission: ['students', 'view'] },
    ],
  },
  {
    group: 'БАЗА ДАННЫХ',
    items: [
      { label: 'Общая база', path: '/students', icon: <Users className="w-4 h-4" />, permission: ['students', 'view'] },
      { label: 'Риски', path: '/at-risk', icon: <AlertTriangle className="w-4 h-4" />, permission: ['students', 'view'] },
    ],
  },
  {
    group: 'РАБОТА',
    items: [
      { label: 'Portfolio UP', path: '/activities', icon: <Award className="w-4 h-4" />, permission: ['portfolio', 'manage'] },
      { label: 'Конспекты', path: '/notes', icon: <BookText className="w-4 h-4" />, permission: ['notes', 'manage'] },
      { label: 'Договоры и акты', path: '/acts', icon: <FileText className="w-4 h-4" />, permission: ['acts', 'view'] },
      { label: 'Чаты', path: '/telegram-inbox', icon: <MessageCircle className="w-4 h-4" />, permission: ['telegram_chats', 'view'] },
      { label: 'На подтверждение', path: '/status-inbox', icon: <ListChecks className="w-4 h-4" />, permission: ['status_history', 'view'] },
      { label: 'Обращения', path: '/complaints', icon: <MessageSquareWarning className="w-4 h-4" />, permission: ['complaints', 'view'] },
    ],
  },
  {
    group: 'СПРАВОЧНИКИ',
    items: [
      { label: 'Университеты', path: '/universities', icon: <GraduationCap className="w-4 h-4" />, permission: ['universities', 'view'] },
      { label: 'Страны', path: '/countries', icon: <Globe className="w-4 h-4" />, permission: ['countries', 'view'] },
      { label: 'База знаний', path: '/knowledge-base', icon: <BookMarked className="w-4 h-4" />, permission: ['knowledge', 'view'] },
    ],
  },
  {
    group: 'АДМИНИСТРАЦИЯ',
    items: [
      { label: 'Финансы', path: '/finances', icon: <DollarSign className="w-4 h-4" />, permission: ['finances', 'view'] },
      { label: 'Шаблоны дорожных карт', path: '/roadmap-templates', icon: <Route className="w-4 h-4" />, permission: ['roadmap_templates', 'manage'] },
    ],
  },
]

// Кабинет финансиста. Право finance_desk:view есть у управления и финансиста —
// ментор группу не увидит.
const FINANCE_ITEMS: NavItem[] = [
  // «Платежи» (14.11.2026) — бывшее «Сегодня»: отдельной страницы платежей нет,
  // дела на сегодня сверху, полные списки ниже. Счётчик — дел на сегодня.
  { label: 'Платежи', path: '/finance', exact: true, icon: <CalendarDays className="w-4 h-4" />, permission: ['finance_desk', 'view'], badge: 'finance_today' },
  { label: 'Договоры', path: '/finance/contracts', icon: <FileText className="w-4 h-4" />, permission: ['finance_desk', 'view'] },
  // «Долги» и «Возвраты» убраны 16.11.2026: на проде пустые, просрочка видна на «Платежах».
  { label: 'Отчёты', path: '/finance/reports', icon: <BarChart3 className="w-4 h-4" />, permission: ['finance_desk', 'view'] },
  // Счётчик — непроверенные правки из Notion + оплаты без чека + расхождения.
  // «финансов» — потому что в кабинете уже есть «Проверка» (задач), а одно
  // имя на два экрана запрещено (navPermissions.test.ts).
  { label: 'Проверка финансов', path: '/finance/review', icon: <ListChecks className="w-4 h-4" />, permission: ['finance_desk', 'view'], badge: 'finance_review' },
  // 15.11: отдельным пунктом, чтобы финансист не искала ссылку на «Платежах».
  { label: 'Настройки писем', path: '/finance/settings', icon: <Mail className="w-4 h-4" />, permission: ['finance_desk', 'manage'] },
]

// У финансиста своё меню: карточки учеников, чаты и задачи ему закрыты,
// поэтому общие группы CRM он не получает вовсе.
const FINANCE_ROLE_GROUPS: NavGroup[] = [
  // «Договоры и акты» убраны 09.11.2026: финансисту нужен только PDF
  // договора — он открывается прямо в «Договорах».
  // «Вознаграждение менторам» и «Сводка по договорам» убраны из меню
  // бухгалтера 01.11.2026: сводка дублирует «Договоры» и «Платежи», выплаты
  // менторам бухгалтер не ведёт. Страницы остаются у админа и МЗК.
  { group: 'ПОМОЩНИК', items: [ASSISTANT_ITEM] },
  { group: 'ФИНАНСЫ', items: FINANCE_ITEMS },
]

const ADMIN_ONLY_ITEMS: NavItem[] = [
  // Все write-эндпоинты регламентов — AdminOnly, поэтому и пункт админский.
  { label: 'Регламенты', path: '/agreements', icon: <ScrollText className="w-4 h-4" />, permission: ['agreements', 'manage'] },
  { label: 'Статистика', path: '/statistics', icon: <BarChart3 className="w-4 h-4" /> },
  { label: 'Настройки', path: '/settings/users', icon: <Settings className="w-4 h-4" />, permission: ['users', 'manage'] },
  // Матрица прав: GET /permissions/matrix отдаётся только админу.
  { label: 'Права доступа', path: '/settings/permissions', icon: <ShieldCheck className="w-4 h-4" />, permission: ['permissions', 'view'] },
]

// Refund-case endpoints are admin/mzk only, so the nav entry must be too —
// a mentor following it would land on a page that 403s immediately.
// То же и у двух разделов ниже: ОКК показывает МЗК только его собственный балл,
// вознаграждения ведут админ и МЗК.
// Подписи двух разделов зависят от роли: «Чекины» — это сводка по команде, а не
// своя отметка (личный чекин живёт баннером в кабинете), а «ОКК МЗК» для админа
// раздел управления, для самого МЗК-менеджера — его собственный балл.
function staffOnlyItems(role: string): NavItem[] {
  return [
    // Очередь самозаписи. Право access_requests:view — у админа и МЗК, поэтому
    // ментор пункта не увидит, хотя список сам по себе staff-only.
    { label: 'Заявки на доступ', path: '/settings/access-requests', icon: <UserPlus className="w-4 h-4" />, permission: ['access_requests', 'view'], badge: 'access_requests' },
    { label: 'Задачи менторов', path: '/mentor-tasks', icon: <ListTodo className="w-4 h-4" />, permission: ['tasks', 'manage'] },
    { label: 'Чекины команды', path: '/checkins', icon: <CalendarCheck className="w-4 h-4" />, permission: ['checkins', 'view'] },
    { label: 'Возвратные кейсы', path: '/refund-cases', icon: <Banknote className="w-4 h-4" />, permission: ['refund_cases', 'manage'] },
    {
      label: role === 'admin' || role === 'academic_head' ? 'ОКК МЗК' : 'Моя оценка ОКК',
      path: '/mzk-quality',
      icon: <Gauge className="w-4 h-4" />,
      permission: ['mzk_quality', 'view'],
    },
    { label: 'Вознаграждение менторов', path: '/mentor-rewards', icon: <Award className="w-4 h-4" />, permission: ['mentor_rewards', 'view'] },
  ]
}

// Те же самые страницы уже стоят в меню кабинета — «Статус» и «Обращения» это
// буквально один компонент на двух адресах. У ментора из-за таких дублей меню
// разрасталось до 15 пунктов в CRM против 19 в кабинете, шесть названий
// пересекались, и он работал в двух параллельных интерфейсах.
//
// У админа и МЗК они остаются: CRM для них надмножество и основное место
// работы (см. комментарий у роутов), выселять их в другую оболочку — обмен
// одного неудобства на другое.
const MENTOR_DUPLICATE_PATHS = new Set(['/status-inbox', '/complaints', '/assistant'])

// Экспортируется ради теста на дубли разделов: состав меню — это поведение,
// и проверять его регуляркой по исходнику было бы слабее, чем вызовом.
export function getNavGroups(role: string): NavGroup[] {
  if (role === 'finance_manager') return FINANCE_ROLE_GROUPS
  if (role !== 'admin' && role !== 'mzk_manager' && role !== 'academic_head' && role !== 'mentor') return []
  const isStaff = role === 'admin' || role === 'mzk_manager' || role === 'academic_head'
  const withoutDuplicates = (items: NavItem[]) =>
    role === 'mentor' ? items.filter((item) => !MENTOR_DUPLICATE_PATHS.has(item.path)) : items
  const groups = [...baseNavGroups.slice(0, -1), { group: 'ФИНАНСЫ', items: FINANCE_ITEMS }, baseNavGroups[baseNavGroups.length - 1]]
  // Меню админа (задание 6, 14.11): старая «Финансы» — временно «Сводка (старая)»
  // до раздела «Отчёты»; «Договоры и акты» — «Акты». У МЗК названия прежние.
  // 15.11: у руководства два «Финансов» путали — старая сводка (выплаты менторам,
  // английский, УП из Notion) теперь «Сводка Notion»; офферы и остатки — в «ФИНАНСЫ».
  const ADMIN_LABELS: Record<string, string> = { '/finances': 'Сводка Notion', '/acts': 'Акты' }
  const MANAGER_LABELS: Record<string, string> = { '/finances': 'Сводка Notion' }
  const labels = role === 'admin' ? ADMIN_LABELS : role === 'mzk_manager' || role === 'academic_head' ? MANAGER_LABELS : {}
  const relabel = (items: NavItem[]) => items.map((i) => labels[i.path] ? { ...i, label: labels[i.path] } : i)
  return groups.map((group) => ({ ...group, items: relabel(withoutDuplicates(group.items)) })).map((group) => {
    if (group.group !== 'АДМИНИСТРАЦИЯ') return group
    return {
      ...group,
      items: [
        ...group.items,
        ...(isStaff ? staffOnlyItems(role) : []),
        ...(role === 'admin' ? ADMIN_ONLY_ITEMS : []),
      ],
    }
  })
}

// Роль нужна ровно затем, чтобы крошка и пункт меню назывались одинаково:
// у «ОКК МЗК» подпись зависит от того, кто смотрит.
function getBreadcrumb(pathname: string, role: string): string {
  const map: Record<string, string> = {
    '/dashboard': 'Обзор',
    '/students': 'Общая база студентов',
    '/students/new': 'Новый студент',
    '/students/distribution': 'Распределение студентов',
    '/my-students': 'Мои студенты',
    '/activities': 'Активности',
    '/notes': 'Конспекты',
    '/countries': 'Справочник стран',
    '/statistics': 'Статистика',
    '/finances': 'Финансы',
    '/finance': 'Платежи',
    '/finance/contracts': 'Договоры',
    '/finance/reports': 'Отчёты',
    '/finance/settings': 'Настройки писем',
    '/finance/review': 'Проверка финансов',
    '/settings/users': 'Пользователи',
    '/settings/access-requests': 'Заявки на доступ',
    '/settings/permissions': 'Права доступа',
    '/roadmap-templates': 'Roadmap-шаблоны',
    '/knowledge-base': 'База знаний',
    '/universities': 'Университеты',
    '/at-risk': 'Зона риска',
    '/migration-conflicts': 'Зона риска',
    '/telegram-inbox': 'Чаты',
    '/status-inbox': 'На подтверждение',
    '/complaints': 'Обращения',
    '/mentor-tasks': 'Задачи менторов',
    '/checkins': 'Чекины команды',
    '/refund-cases': 'Возвратные кейсы',
    '/agreements': 'Регламенты',
    '/mzk-quality': role === 'admin' || role === 'academic_head' ? 'ОКК МЗК' : 'Моя оценка ОКК',
    '/mentor-rewards': 'Вознаграждения менторов',
  }
  if (pathname.match(/^\/universities\/[^/]+$/)) return 'Университет'
  if (pathname.match(/^\/countries\/[^/]+$/)) return 'Страна'
  // Точные пути под /students проверяем раньше маски карточки: иначе
  // «/students/new» и «/students/distribution» читаются как id студента, и обе
  // подписи из карты выше остаются мёртвыми.
  if (map[pathname]) return map[pathname]
  if (pathname.match(/^\/students\/[^/]+$/)) return 'Карточка студента'
  if (pathname.match(/^\/notes\/session\/[^/]+$/)) return 'Сессия конспекта'
  if (pathname.match(/^\/notes\/[^/]+$/)) return 'Конспект'
  if (pathname.match(/^\/telegram-inbox\/[^/]+$/)) return 'Чат'
  return map[pathname] || ''
}

export const AppLayout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, logout, can } = useAuth()
  const location = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  useLightShellTheme()
  // Раздел «Финансы» — строго светлый, без переключателя (ТЗ бухгалтера).
  // У финансиста весь интерфейс — этот раздел; у остальных — только /finance*.
  const isFinance = user?.role === 'finance_manager' || location.pathname === '/finance' || location.pathname.startsWith('/finance/')
  const isAssistant = location.pathname === '/assistant' || location.pathname.startsWith('/assistant/')
  // Правка денег (из Notion или в платформе) — страницы раздела обновляются
  // сразу, не дожидаясь минутного опроса.
  const queryClient = useQueryClient()
  useWsEvent('finance.changed', () => {
    if (isFinance) queryClient.invalidateQueries({ queryKey: financeKeys.all })
  })
  // main здесь — собственный скролл-контейнер, поэтому прокрутку приходится
  // восстанавливать руками: см. use-scroll-restoration.
  const mainRef = useRef<HTMLElement>(null)
  useScrollRestoration(mainRef)

  const navGroups = user ? filterNavByPermission(getNavGroups(user.role), can) : []

  // Счётчик заявок. Спрашиваем, только если пункт виден: у ментора эта ручка
  // отвечает 403, и запрос был бы гарантированной ошибкой в консоли.
  const showsAccessRequests = navGroups.some((g) =>
    g.items.some((i) => i.badge === 'access_requests'),
  )
  const { data: accessRequestCount } = useQuery({
    queryKey: ['access-requests', 'count'],
    queryFn: accessRequestsApi.count,
    enabled: showsAccessRequests,
    refetchInterval: 60_000,
    retry: false,
  })
  const showsFinance = navGroups.some((g) => g.items.some((i) => i.badge?.startsWith('finance_')))
  const { data: financeCounters } = useQuery({
    queryKey: financeKeys.counters(),
    queryFn: financeApi.counters,
    enabled: showsFinance,
    refetchInterval: 60_000,
    retry: false,
  })
  const badgeCounts: Record<NavBadge, number> = {
    access_requests: accessRequestCount?.total ?? 0,
    finance_due_today: financeCounters?.due_today ?? 0,
    finance_overdue: financeCounters?.overdue ?? 0,
    finance_today: financeCounters?.today_tasks ?? financeCounters?.due_today ?? 0,
    finance_review: financeCounters?.review ?? 0,
  }
  const breadcrumb = getBreadcrumb(location.pathname, user?.role ?? '')
  const visiblePaths = new Set(navGroups.flatMap((group) => group.items.map((item) => item.path)))

  // Закрываем мобильное меню при переходе на другую страницу
  useEffect(() => {
    setMobileOpen(false)
  }, [location.pathname])

  // Блокируем прокрутку фона, пока открыт drawer
  useEffect(() => {
    if (mobileOpen) {
      document.body.style.overflow = 'hidden'
      return () => {
        document.body.style.overflow = ''
      }
    }
  }, [mobileOpen])

  return (
    <div data-theme="light" className="crm-shell flex h-[100dvh] min-w-0 overflow-hidden">
      {/* Backdrop для мобильного меню */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/50 lg:hidden"
          onClick={() => setMobileOpen(false)}
          aria-hidden="true"
        />
      )}
      {/* Sidebar: drawer на мобильных/планшете-портрете, статичный от lg */}
      <aside
        className={cn(
          'fixed inset-y-0 left-0 z-50 flex flex-col w-64 max-w-[85vw] bg-sidebar border-r border-white/10',
          'transform transition-transform duration-200 ease-out',
          mobileOpen ? 'translate-x-0' : '-translate-x-full',
          'lg:static lg:z-auto lg:w-[248px] lg:min-w-[248px] lg:max-w-none lg:shrink-0 lg:translate-x-0 lg:transition-none'
        )}
      >
        {/* Логотип + переключатель оболочек (общий с кабинетом) */}
        <div className="relative flex items-center justify-between px-4 py-5 border-b border-white/10">
          <ShellSwitcher current="crm" accentClass="bg-brand" className="flex-1" />
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            className="p-1 -mr-1 text-white/60 hover:text-white lg:hidden ml-2"
            aria-label="Закрыть меню"
          >
            <X className="w-5 h-5" />
          </button>
        </div>
        {/* Nav */}
        <nav className="flex-1 overflow-y-auto py-4">
          {navGroups.map((group, groupIndex) => (
            <div key={group.group}>
              <div
                className={cn(
                  'mx-3 px-3 pb-1 text-[10px] font-bold uppercase tracking-[0.2em] text-white/55',
                  groupIndex > 0 && 'pt-4'
                )}
              >
                {group.group}
              </div>
              <div className="space-y-1">
                {group.items.map((item) => {
                  const isActive =
                    location.pathname === item.path ||
                    // Со слэшем: иначе «/finance» горел бы и на «/finances».
                    (!item.exact && item.path !== '/' && location.pathname.startsWith(`${item.path}/`))
                  return (
                    <Link
                      key={item.path}
                      to={item.path}
                      className={cn(
                        'flex items-center gap-2.5 mx-3 px-3 py-2.5 rounded-ctl text-[14px] font-medium transition-colors duration-150',
                        isActive
                          ? 'bg-brand text-black'
                          : 'text-white/65 hover:bg-white/[0.06] hover:text-white/85'
                      )}
                    >
                      <span className={isActive ? 'text-black' : 'text-white/50'}>
                        {item.icon}
                      </span>
                      <span className={cn('min-w-0 flex-1', isFinance ? 'leading-tight' : 'truncate')}>{item.label}</span>
                      {item.badge && badgeCounts[item.badge] > 0 && (
                        <span
                          className={cn(
                            'ml-auto shrink-0 rounded-pill px-1.5 py-0.5 text-[11px] font-bold tabular-nums',
                            // У активного пункта (жёлтая плашка) счётчик наоборот —
                            // чёрный с жёлтой цифрой; цвет держит nav-badge-inverse
                            // в index.css: общее правило красит всё на жёлтом в чёрный.
                            isActive ? 'nav-badge-inverse bg-black'
                              // В финансах жёлтый — только активный пункт (правила дизайна 14.11).
                              : item.badge.startsWith('finance_') ? 'bg-white/15 text-white' : 'bg-brand text-black',
                          )}
                          // Цвет не единственный носитель смысла: число рядом
                          // с пунктом читается и без него. Подсказка — что считается.
                          aria-label={BADGE_LABELS[item.badge](badgeCounts[item.badge])}
                          title={BADGE_LABELS[item.badge](badgeCounts[item.badge])}
                        >
                          {badgeCounts[item.badge]}
                        </span>
                      )}
                    </Link>
                  )
                })}
              </div>
            </div>
          ))}
        </nav>
        <div className="mt-auto border-t border-white/10 px-3 py-4 pb-[max(1rem,env(safe-area-inset-bottom))] space-y-1">
          <button
            onClick={() => logout()}
            className="flex w-full items-center gap-3 rounded-ctl px-3 py-2.5 text-left text-sm font-medium text-white/50 transition hover:bg-white/[0.06] hover:text-white/85"
          >
            <LogOut className="w-4 h-4" />
            Выйти
          </button>
        </div>
      </aside>
      {/* Main */}
      <div className="crm-content flex flex-col flex-1 min-w-0 overflow-hidden">
        {/* Header */}
        <header className="crm-header flex min-h-14 items-center gap-2 border-b px-3 py-3 shrink-0 sm:gap-3 sm:px-4 md:px-6 md:py-4">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="crm-muted p-1.5 -ml-1.5 hover:text-brand lg:hidden"
            aria-label="Открыть меню"
          >
            <Menu className="w-5 h-5" />
          </button>
          {isFinance ? (
            <FinanceHeaderSearch />
          ) : (
            <div className="flex items-center gap-2 text-[11px] uppercase tracking-caps min-w-0">
              <span className="crm-muted-secondary hidden sm:inline">TeenTechEd</span>
              {breadcrumb && (
                <>
                  <span className="crm-muted-secondary hidden sm:inline">/</span>
                  <span className="font-medium truncate">{breadcrumb}</span>
                </>
              )}
            </div>
          )}
          <div className="ml-auto flex shrink-0 items-center gap-1.5 sm:gap-2">
            <NotificationsBell countTone={isFinance ? 'danger' : 'brand'} finance={isFinance} />
          </div>
        </header>
        {/* Content */}
        <main ref={mainRef} data-assistant-scope className={cn('app-main relative flex-1 overflow-x-hidden overflow-y-auto', isAssistant ? 'p-0' : 'p-3 sm:p-4 md:p-6', isFinance && 'fin bg-[var(--fin-bg)] md:p-8')}>
          {/* Ассистент — полноэкранный чат: без отступов и ограничения ширины, один фон. */}
          <div className={`mx-auto w-full ${isAssistant ? '' : ['/students', '/students/distribution', '/dashboard'].includes(location.pathname) || isFinance ? 'max-w-[1440px]' : 'max-w-[1180px]'}`}>
            <React.Suspense
              fallback={(
                <div className="flex min-h-[50vh] items-center justify-center text-sm crm-muted">
                  <span className="mr-3 h-2.5 w-2.5 animate-pulse rounded-full bg-brand" />
                  Загрузка…
                </div>
              )}
            >
              <AssistantDockProvider pageTitle={breadcrumb || 'TeenTechEd'}>{children}</AssistantDockProvider>
            </React.Suspense>
          </div>
        </main>
        <nav aria-label="Мобильная навигация" className="flex shrink-0 items-stretch border-t border-p-line bg-p-panel pb-[env(safe-area-inset-bottom)] lg:hidden">
          {[
            { label: 'Обзор', path: '/dashboard', icon: <LayoutDashboard className="h-5 w-5" /> },
            { label: 'Ученики', path: '/students', icon: <Users className="h-5 w-5" /> },
            { label: 'Чаты', path: '/telegram-inbox', icon: <MessageCircle className="h-5 w-5" /> },
          ].filter((item) => visiblePaths.has(item.path)).map((item) => (
            <Link key={item.path} to={item.path} className={cn('flex min-h-16 flex-1 flex-col items-center justify-center gap-1 text-xs text-p-muted', (location.pathname === item.path || location.pathname.startsWith(`${item.path}/`)) && 'text-p-text font-semibold')}>
              <span className={cn('grid h-6 w-6 place-items-center rounded-ctl', (location.pathname === item.path || location.pathname.startsWith(`${item.path}/`)) && 'bg-brand text-black')}>{item.icon}</span>
              {item.label}
            </Link>
          ))}
          {navGroups.some((group) => group.group === 'РАБОТА') && (
            <button type="button" onClick={() => setMobileOpen(true)} className="flex min-h-16 flex-1 flex-col items-center justify-center gap-1 text-xs text-p-muted">
              <ListTodo className="h-5 w-5" />Работа
            </button>
          )}
          <button type="button" onClick={() => setMobileOpen(true)} className="flex min-h-16 flex-1 flex-col items-center justify-center gap-1 text-xs text-p-muted">
            <Menu className="h-5 w-5" />Ещё
          </button>
        </nav>
      </div>
    </div>
  )
}
