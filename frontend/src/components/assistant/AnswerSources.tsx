import { useState } from 'react'
import { ChevronDown, ChevronRight, Download, AlertTriangle } from 'lucide-react'
import type { AssistantSource } from '@/api/assistant'
import { cn } from '@/lib/utils'

export const TOOL_LABELS: Record<string, string> = {
  query_metric: 'Метрика',
  run_sql: 'Запрос к базе',
  describe_table: 'Структура данных',
  export_to_excel: 'Выгрузка',
  search_students: 'Поиск учеников',
  count_students: 'Подсчёт учеников',
  get_student_profile: 'Карточка ученика',
  get_last_messages: 'Последние сообщения Telegram',
  search_telegram: 'Поиск в Telegram',
  unanswered_chats: 'Неотвеченные чаты',
  telegram_digest: 'Сводка по чатам',
  list_meetings: 'Встречи',
  get_note: 'Конспекты',
  search_transcripts: 'Поиск в транскриптах',
  student_roadmap_progress: 'Прогресс роадмапа',
  overdue_tasks: 'Просроченные задачи',
  tasks_pending_review: 'Задачи на проверке',
  contract_summary: 'Договор и оплаты',
  payments_period: 'Платежи за период',
  debts_overview: 'Долги',
  student_applications: 'Подачи в вузы',
  student_universities: 'Список вузов',
  portfolio_activities: 'Портфолио',
  mentor_load: 'Нагрузка менторов',
  list_staff: 'Сотрудники',
  search_knowledge: 'База знаний',
  get_confidential_notes: 'Конфиденциальные заметки',
  read_attachment: 'Файл',
}

const ARG_LABELS: Record<string, string> = {
  metric: 'метрика',
  agg: 'считаем',
  group_by: 'разрез',
  filters: 'фильтры',
  period: 'период',
  date_from: 'с',
  date_to: 'по',
  show: 'вид',
  top_n: 'строк',
}

const PERIOD_LABELS: Record<string, string> = {
  today: 'сегодня',
  yesterday: 'вчера',
  this_week: 'эта неделя',
  last_week: 'прошлая неделя',
  last_7_days: 'последние 7 дней',
  this_month: 'этот месяц',
  last_month: 'прошлый месяц',
  last_30_days: 'последние 30 дней',
  this_quarter: 'этот квартал',
  this_year: 'этот год',
  last_year: 'прошлый год',
  all_time: 'всё время',
  custom: 'свой период',
}

const SHOW_LABELS: Record<string, string> = { number: 'число', table: 'таблица', list: 'список' }

function valueText(key: string, value: unknown): string {
  if (key === 'period' && typeof value === 'string') return PERIOD_LABELS[value] ?? value
  if (key === 'show' && typeof value === 'string') return SHOW_LABELS[value] ?? value
  if (Array.isArray(value)) return value.map(String).join(', ')
  if (value && typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${k} = ${Array.isArray(v) ? v.join(', ') : String(v)}`)
      .join('; ')
  }
  return String(value)
}

export function argsText(args: Record<string, unknown>, tool?: string): string {
  return Object.entries(args)
    .filter(([key, value]) => {
      if (key === 'sql' || key === 'purpose' || value === null || value === '' || value === undefined) return false
      if (Array.isArray(value) && !value.length) return false
      if (value && typeof value === 'object' && !Array.isArray(value) && !Object.keys(value).length) return false
      return true
    })
    .map(([key, value]) => {
      const label = tool === 'query_metric' ? ARG_LABELS[key] ?? key : key
      return `${label}: ${tool === 'query_metric' ? valueText(key, value) : typeof value === 'object' ? JSON.stringify(value) : String(value)}`
    })
    .join(' · ')
}

/** Свёрнутый блок «Как посчитано»: какие инструменты, с какими фильтрами, SQL. */
export function AnswerSources({
  sources,
  canExport,
  onExport,
  exporting,
}: {
  sources: AssistantSource[]
  canExport: boolean
  onExport: (source: AssistantSource) => void
  exporting?: string | null
}) {
  const [open, setOpen] = useState(false)
  if (!sources.length) return null
  const exportable = canExport ? sources.filter((s) => s.sql && !s.error) : []
  return (
    <div className="mt-2 space-y-2">
      {exportable.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {exportable.map((s, i) => (
            <button
              key={s.id}
              type="button"
              onClick={() => onExport(s)}
              disabled={exporting === s.id}
              className="inline-flex items-center gap-1.5 rounded-ctl border border-ds-line bg-ds-panel px-2.5 py-1 text-xs text-ds-ink hover:border-ds-accent-dim disabled:opacity-50"
            >
              <Download className="h-3.5 w-3.5" />
              {exporting === s.id ? 'Готовлю файл…' : exportable.length > 1 ? `Выгрузить (${i + 1})` : 'Выгрузить в Excel'}
            </button>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 text-xs text-ds-muted hover:text-ds-ink"
        aria-expanded={open}
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        Как посчитано
      </button>
      {open && (
        <ol className="space-y-2 rounded-panel border border-ds-line bg-ds-panel2 p-3 text-xs">
          {sources.map((s) => (
            <li key={s.id} className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-ds-ink">{TOOL_LABELS[s.tool] ?? s.tool}</span>
                {s.total_rows !== null && s.total_rows !== undefined && (
                  <span className="text-ds-muted">
                    {s.truncated && s.shown_rows !== null ? `показано ${s.shown_rows} из ${s.total_rows}` : `строк: ${s.total_rows}`}
                  </span>
                )}
                {s.truncated && (
                  <span className="inline-flex items-center gap-1 text-ds-accentText">
                    <AlertTriangle className="h-3 w-3" /> неполные данные
                  </span>
                )}
                {s.error && <span className="text-ds-danger">ошибка: {s.error}</span>}
              </div>
              {typeof s.args?.purpose === 'string' && <div className="text-ds-muted">{s.args.purpose}</div>}
              {argsText(s.args, s.tool) && <div className="text-ds-muted">{argsText(s.args, s.tool)}</div>}
              {s.sql && (
                <pre className={cn('overflow-x-auto whitespace-pre-wrap rounded-ctl bg-ds-bg p-2 font-mono text-[11px] text-ds-ink')}>
                  {s.sql}
                </pre>
              )}
              {s.note && <div className="text-ds-muted">{s.note}</div>}
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}
