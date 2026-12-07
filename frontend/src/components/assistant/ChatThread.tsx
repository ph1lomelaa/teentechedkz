import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle, Check, Copy, FileText, Loader2, TextQuote, ThumbsDown, ThumbsUp, User, UserRound, X,
} from 'lucide-react'
import {
  assistantApi,
  assistantKeys,
  type AssistantContextItem,
  type AssistantJob,
  type AssistantMessage,
  type AssistantSource,
} from '@/api/assistant'
import { toast } from '@/hooks/use-toast'
import { cn } from '@/lib/utils'
import { AnswerSources } from './AnswerSources'
import { AttachmentGallery } from './Attachments'
import { ChatMarkdown } from './ChatMarkdown'
import type { LiveAnswer, Pending } from './useAssistantChat'

export function Avatar({ pulse, className }: { pulse?: boolean; className?: string }) {
  return (
    <div
      className={cn(
        'flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-ds-accent text-black shadow-sm',
        pulse && 'animate-pulse',
        className,
      )}
    >
      <SparkIcon className="h-[18px] w-[18px]" />
    </div>
  )
}

export function SparkIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} fill="currentColor" aria-hidden>
      <path d="M12 2.5l1.9 5.6 5.6 1.9-5.6 1.9L12 17.5l-1.9-5.6L4.5 10l5.6-1.9L12 2.5z" />
      <path d="M18.5 15l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8.8-2.2z" opacity=".7" />
    </svg>
  )
}

export function AssistantRow({ children, pulse, compact }: { children: ReactNode; pulse?: boolean; compact?: boolean }) {
  return (
    <div className={cn('flex', compact ? 'gap-2.5' : 'gap-3.5')}>
      <Avatar pulse={pulse} className={compact ? 'h-7 w-7' : undefined} />
      <div className="min-w-0 flex-1 pt-0.5">{children}</div>
    </div>
  )
}

const CONTEXT_ICON = { student: User, staff: UserRound, page: FileText, selection: TextQuote } as const

export function contextLabel(item: AssistantContextItem) {
  if (item.kind === 'selection') return `«${(item.text ?? '').replace(/\s+/g, ' ').slice(0, 60)}${(item.text ?? '').length > 60 ? '…' : ''}»`
  return item.title || item.path || 'Страница'
}

export function contextHref(item: AssistantContextItem) {
  if (item.kind === 'student' && item.id) return `/workspace/students/${item.id}`
  if (item.kind === 'page' && item.path) return item.path
  return null
}

/** Плашка объекта платформы: ученик, сотрудник, страница, выделенный текст. */
export function ContextChip({ item, onRemove, suggested, onAccept, linked }: {
  item: AssistantContextItem
  onRemove?: () => void
  /** Предложенный (ещё не прикреплённый) объект — пунктирная рамка, клик прикрепляет. */
  suggested?: boolean
  onAccept?: () => void
  linked?: boolean
}) {
  const Icon = CONTEXT_ICON[item.kind]
  const kindText = { student: 'Ученик', staff: 'Сотрудник', page: 'Страница', selection: 'Выделенный текст' }[item.kind]
  const href = linked ? contextHref(item) : null
  const body = (
    <>
      <span
        className={cn(
          'flex h-5 w-5 shrink-0 items-center justify-center rounded-md',
          suggested ? 'bg-ds-panel2 text-ds-muted' : 'bg-ds-accent/15 text-ds-accentText',
        )}
      >
        <Icon className="h-3 w-3" />
      </span>
      <span className="min-w-0 truncate">{contextLabel(item)}</span>
    </>
  )
  return (
    <span
      title={`${kindText}: ${item.kind === 'selection' ? item.text : contextLabel(item)}${suggested ? ' — нажмите, чтобы прикрепить' : ''}`}
      className={cn(
        'inline-flex h-8 max-w-[260px] items-center gap-1.5 rounded-full pl-1.5 text-[13px] transition',
        onRemove ? 'pr-1' : 'pr-3',
        suggested
          ? 'border border-dashed border-ds-line text-ds-muted hover:border-ds-accent/60 hover:text-ds-ink'
          : 'border border-ds-line bg-ds-panel2/60 text-ds-ink',
      )}
    >
      {suggested && onAccept ? (
        <button type="button" onClick={onAccept} className="flex min-w-0 items-center gap-1.5">
          {body}
          <span className="text-[11px] text-ds-muted2">+ прикрепить</span>
        </button>
      ) : href ? (
        <Link to={href} className="flex min-w-0 items-center gap-1.5 hover:underline">{body}</Link>
      ) : (
        <span className="flex min-w-0 items-center gap-1.5">{body}</span>
      )}
      {onRemove && (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Убрать «${contextLabel(item)}»`}
          className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-ds-muted2 hover:bg-ds-panel hover:text-ds-ink"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </span>
  )
}

export function UserRow({ message }: { message: Pick<AssistantMessage, 'content' | 'attachments' | 'context'> }) {
  const context = message.context ?? []
  return (
    <div className="flex flex-col items-end gap-2">
      {context.length > 0 && (
        <div className="flex max-w-[85%] flex-wrap justify-end gap-1.5">
          {context.map((c, i) => <ContextChip key={i} item={c} linked />)}
        </div>
      )}
      {message.attachments && message.attachments.length > 0 && (
        <AttachmentGallery attachments={message.attachments} align="end" />
      )}
      <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-[22px] rounded-br-md bg-ds-panel2 px-4 py-2.5 text-[15px] leading-6 text-ds-ink">
        {message.content}
      </div>
    </div>
  )
}

function ActionButton({ label, active, onClick, children }: {
  label: string
  active?: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={onClick}
      className={cn(
        'flex h-8 w-8 items-center justify-center rounded-lg transition hover:bg-ds-panel2 hover:text-ds-ink',
        active ? 'text-ds-accentText' : 'text-ds-muted2',
      )}
    >
      {children}
    </button>
  )
}

function AnswerActions({ message, threadId }: { message: AssistantMessage; threadId: string }) {
  const qc = useQueryClient()
  const [copied, setCopied] = useState(false)
  const [fixOpen, setFixOpen] = useState(false)
  const [fix, setFix] = useState('')
  const rate = useMutation({
    mutationFn: ({ good, comment }: { good: boolean; comment?: string }) =>
      assistantApi.feedback(message.id, good, comment),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: assistantKeys.thread(threadId) })
      if (res.correction) {
        qc.invalidateQueries({ queryKey: ['assistant', 'memory'] })
        setFixOpen(false)
        setFix('')
        toast({ title: 'Спасибо! Поправку проверит руководитель — потом ассистент будет её учитывать.' })
      } else if (res.candidate) toast({ title: 'Спасибо! Ответ поможет ассистенту отвечать точнее.' })
    },
    onError: () => toast({ title: 'Не удалось сохранить оценку', variant: 'destructive' }),
  })
  const current = message.feedback?.good
  const sentFix = current === false && !!message.feedback?.comment
  return (
    <div className="mt-1">
    <div className="-ml-1.5 flex items-center gap-0.5">
      <ActionButton
        label={copied ? 'Скопировано' : 'Копировать'}
        onClick={() => {
          void navigator.clipboard?.writeText(message.content)
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        }}
      >
        {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
      </ActionButton>
      <ActionButton label="Хороший ответ" active={current === true} onClick={() => rate.mutate({ good: true })}>
        <ThumbsUp className="h-4 w-4" />
      </ActionButton>
      <ActionButton
        label="Плохой ответ"
        active={current === false}
        onClick={() => {
          rate.mutate({ good: false })
          setFixOpen(true)
        }}
      >
        <ThumbsDown className="h-4 w-4" />
      </ActionButton>
      {sentFix && !fixOpen && <span className="ml-1 text-xs text-ds-muted2">Поправка отправлена на проверку</span>}
    </div>
    {fixOpen && (
      <form
        className="mt-2 max-w-xl rounded-xl border border-ds-line bg-ds-panel p-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (fix.trim().length >= 3) rate.mutate({ good: false, comment: fix.trim() })
        }}
      >
        <label htmlFor={`fix-${message.id}`} className="text-sm font-medium text-ds-ink">
          Как правильно?
        </label>
        <textarea
          id={`fix-${message.id}`}
          value={fix}
          onChange={(e) => setFix(e.target.value)}
          rows={2}
          maxLength={1000}
          placeholder="Например: Инара — это ментор Раимбекова Инара; страну берём из основной заявки"
          className="mt-1.5 w-full resize-y rounded-lg border border-ds-line bg-ds-bg px-3 py-2 text-sm text-ds-ink outline-none focus:border-ds-accent"
        />
        <div className="mt-2 flex items-center justify-end gap-2">
          <button
            type="button"
            className="rounded-lg px-3 py-1.5 text-sm text-ds-muted hover:text-ds-ink"
            onClick={() => setFixOpen(false)}
          >
            Не сейчас
          </button>
          <button
            type="submit"
            disabled={fix.trim().length < 3 || rate.isPending}
            className="rounded-lg bg-ds-accent px-3 py-1.5 text-sm font-medium text-black disabled:opacity-50"
          >
            Отправить
          </button>
        </div>
      </form>
    )}
    </div>
  )
}

function JobCard({ job, compact }: { job: AssistantJob; compact?: boolean }) {
  const qc = useQueryClient()
  const active = job.status === 'queued' || job.status === 'running'
  const { data } = useQuery({
    queryKey: assistantKeys.job(job.id),
    queryFn: () => assistantApi.job(job.id),
    initialData: job,
    refetchInterval: (q) => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 2000 : false),
    enabled: active,
  })
  const current = data ?? job
  useEffect(() => {
    if (current.status === 'done') qc.invalidateQueries({ queryKey: assistantKeys.threads })
  }, [current.status, qc])
  const pct = Math.round((current.done / Math.max(1, current.total)) * 100)
  return (
    <AssistantRow compact={compact}>
      <div className="rounded-2xl border border-ds-line bg-ds-panel p-4">
        <div className="mb-2 text-xs font-semibold uppercase tracking-wider text-ds-muted">Сводка по Telegram-чатам</div>
        {current.status === 'done' && current.result ? (
          <ChatMarkdown>{current.result}</ChatMarkdown>
        ) : current.status === 'failed' ? (
          <div className="text-sm text-ds-danger">Не удалось: {current.error}</div>
        ) : (
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-sm text-ds-muted">
              <Loader2 className="h-4 w-4 animate-spin" /> Обрабатываю {current.done} из {current.total} чатов…
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-ds-panel2">
              <div className="h-full rounded-full bg-ds-accent transition-all" style={{ width: `${pct}%` }} />
            </div>
          </div>
        )}
      </div>
    </AssistantRow>
  )
}

/** Лента диалога: вопросы, ответы с источниками, фоновые сводки и ответ, который печатается сейчас. */
export function ChatMessages({
  messages, jobs, pending, live, threadId, loading, canExport, onExport, exporting, compact,
}: {
  messages: AssistantMessage[]
  jobs: AssistantJob[]
  pending: Pending | null
  live: LiveAnswer | null
  threadId: string | null
  loading?: boolean
  canExport: boolean
  onExport: (source: AssistantSource) => void
  exporting: string | null
  compact?: boolean
}) {
  return (
    <div className={cn('flex flex-col', compact ? 'gap-6' : 'gap-8')}>
      {loading && (
        <div className="flex justify-center py-10 text-ds-muted"><Loader2 className="h-5 w-5 animate-spin" /></div>
      )}
      {messages.map((m) =>
        m.role === 'user' ? (
          <UserRow key={m.id} message={m} />
        ) : (
          <AssistantRow key={m.id} compact={compact}>
            {m.error ? (
              <div className="inline-flex items-start gap-2 rounded-2xl border border-ds-danger/30 bg-ds-danger/5 px-4 py-3 text-sm text-ds-danger">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{m.content}</span>
              </div>
            ) : (
              <>
                {m.truncated && (
                  <div className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-ds-accent/10 px-3 py-1 text-xs font-medium text-ds-accentText">
                    <AlertTriangle className="h-3.5 w-3.5" /> Данные неполные — показана часть строк
                  </div>
                )}
                <ChatMarkdown className={compact ? 'text-[14px] leading-6' : undefined}>{m.content}</ChatMarkdown>
                <AnswerSources sources={m.sources ?? []} canExport={canExport} onExport={onExport} exporting={exporting} />
                {threadId && <AnswerActions message={m} threadId={threadId} />}
              </>
            )}
          </AssistantRow>
        ),
      )}
      {jobs.map((j) => <JobCard key={j.id} job={j} compact={compact} />)}
      {pending && (
        <>
          <UserRow message={{ content: pending.text, attachments: pending.attachments, context: pending.context }} />
          <AssistantRow pulse={!live?.text && !live?.displays.length} compact={compact}>
            {/* Пока ответа нет — только три точки (и полоска для длинных сводок), без «Думаю…». */}
            {!live?.text && !live?.displays.length && (
              <div className="mb-2 flex h-6 items-center gap-2 text-sm text-ds-muted" aria-label="Ассистент отвечает">
                <span className="flex gap-1" aria-hidden>
                  {[0, 1, 2].map((i) => (
                    <span
                      key={i}
                      className="h-1.5 w-1.5 animate-bounce rounded-full bg-ds-accent"
                      style={{ animationDelay: `${i * 120}ms` }}
                    />
                  ))}
                </span>
                {live?.status}
                {live?.progress && (
                  <span className="ml-1 h-1 w-24 overflow-hidden rounded-full bg-ds-panel2">
                    <span
                      className="block h-full bg-ds-accent"
                      style={{ width: `${Math.round((live.progress.done / Math.max(1, live.progress.total)) * 100)}%` }}
                    />
                  </span>
                )}
              </div>
            )}
            {live?.text && <ChatMarkdown className={compact ? 'text-[14px] leading-6' : undefined}>{live.text}</ChatMarkdown>}
            {live?.displays.map((d, i) => <ChatMarkdown key={i} className="mt-3">{d}</ChatMarkdown>)}
          </AssistantRow>
        </>
      )}
    </div>
  )
}

/** Выгрузка таблицы ответа в Excel — общая для страницы и мини-окна. */
export function useExport() {
  const [exporting, setExporting] = useState<string | null>(null)
  const onExport = async (source: AssistantSource) => {
    setExporting(source.id)
    try {
      const result = await assistantApi.createExport(source.id)
      await assistantApi.downloadExport(result.id, result.file_name)
      toast({ title: `Файл готов: ${result.rows} строк`, description: result.note ?? undefined })
    } catch (e: unknown) {
      const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
      toast({ title: detail ?? 'Не удалось выгрузить', variant: 'destructive' })
    } finally {
      setExporting(null)
    }
  }
  return { exporting, onExport }
}
