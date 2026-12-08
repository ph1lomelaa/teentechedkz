import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen, CalendarDays, ImagePlus, ListChecks, Loader2, MessageCircle, MessageSquareWarning,
  PanelLeftClose, PanelLeftOpen, Search, SquarePen, Trash2, Users, Wallet,
} from 'lucide-react'
import { assistantApi, assistantKeys, type AssistantThread } from '@/api/assistant'
import { Avatar, ChatMessages, useExport } from '@/components/assistant/ChatThread'
import { Composer } from '@/components/assistant/Composer'
import { CorrectionsPanel } from '@/components/assistant/CorrectionsPanel'
import { useSharedAssistantChat } from '@/components/assistant/AssistantDock'
import { useAssistantChat } from '@/components/assistant/useAssistantChat'
import { useAuth } from '@/contexts/AuthContext'
import { cn } from '@/lib/utils'

// v2: раньше список был открыт по умолчанию — старое сохранённое «open» не учитываем.
const SIDEBAR_KEY = 'assistant.sidebar.v2'

/** Высота «до низа окна» от верхнего края элемента — чат занимает весь экран под шапкой. */
function useFillHeight<T extends HTMLElement>() {
  const ref = useRef<T | null>(null)
  const [height, setHeight] = useState<number | null>(null)
  const update = useCallback(() => {
    if (!ref.current) return
    const top = ref.current.getBoundingClientRect().top + window.scrollY
    const next = Math.max(480, Math.round(window.innerHeight - top))
    setHeight((prev) => (prev === next ? prev : next))
  }, [])
  // Пересчёт после каждой отрисовки: шапка и полосы над чатом появляются не сразу.
  useLayoutEffect(update)
  useEffect(() => {
    window.addEventListener('resize', update)
    const ro = new ResizeObserver(update)
    ro.observe(document.body)
    return () => {
      window.removeEventListener('resize', update)
      ro.disconnect()
    }
  }, [update])
  return { ref, height }
}

function greeting(name?: string | null) {
  const h = new Date().getHours()
  const part = h < 5 ? 'Доброй ночи' : h < 12 ? 'Доброе утро' : h < 18 ? 'Добрый день' : 'Добрый вечер'
  const first = name?.trim().split(/\s+/)[0]
  return first ? `${part}, ${first}` : part
}

function suggestionIcon(text: string) {
  const t = text.toLowerCase()
  if (/telegram|чат|написал/.test(t)) return MessageCircle
  if (/встреч|конспект|созвон/.test(t)) return CalendarDays
  if (/задач|просроч/.test(t)) return ListChecks
  if (/оплат|долг|деньг|финанс/.test(t)) return Wallet
  if (/как в платформе|как /.test(t)) return BookOpen
  return Users
}

function groupThreads(threads: AssistantThread[]) {
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
  const today = startOfDay(new Date())
  const groups: { title: string; items: AssistantThread[] }[] = [
    { title: 'Сегодня', items: [] },
    { title: 'Вчера', items: [] },
    { title: 'Последние 7 дней', items: [] },
    { title: 'Раньше', items: [] },
  ]
  for (const t of threads) {
    const ts = t.updated_at ? startOfDay(new Date(t.updated_at)) : 0
    const days = Math.round((today - ts) / 86_400_000)
    groups[days <= 0 ? 0 : days === 1 ? 1 : days < 7 ? 2 : 3].items.push(t)
  }
  return groups.filter((g) => g.items.length)
}

function ThreadList({
  threads, activeId, busy, onSelect, onDelete, onNew, onClose,
}: {
  threads: AssistantThread[]
  activeId: string | null
  busy: boolean
  onSelect: (id: string) => void
  onDelete: (id: string) => void
  onNew: () => void
  onClose: () => void
}) {
  const [query, setQuery] = useState('')
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return q ? threads.filter((t) => t.title.toLowerCase().includes(q)) : threads
  }, [threads, query])
  const groups = groupThreads(filtered)
  return (
    <aside className="flex h-full w-[272px] shrink-0 flex-col border-r border-ds-line bg-ds-bg">
      <div className="flex items-center gap-1 px-3 pb-2 pt-3">
        <button
          type="button"
          onClick={onClose}
          className="flex h-9 w-9 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink"
          aria-label="Скрыть список диалогов"
          title="Скрыть список"
        >
          <PanelLeftClose className="h-[18px] w-[18px]" />
        </button>
        <div className="flex-1" />
        <button
          type="button"
          onClick={onNew}
          disabled={busy}
          className="flex h-9 w-9 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink disabled:opacity-40"
          aria-label="Новый диалог"
          title="Новый диалог"
        >
          <SquarePen className="h-[18px] w-[18px]" />
        </button>
      </div>
      <div className="px-3 pb-2">
        <button
          type="button"
          onClick={onNew}
          disabled={busy}
          className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm font-medium text-ds-ink transition hover:bg-ds-panel2 disabled:opacity-40"
        >
          <span className="flex h-6 w-6 items-center justify-center rounded-full bg-ds-accent text-black">
            <SquarePen className="h-3.5 w-3.5" />
          </span>
          Новый диалог
        </button>
        <label className="mt-1 flex items-center gap-2 rounded-xl px-3 py-2 text-sm text-ds-muted focus-within:bg-ds-panel2">
          <Search className="h-4 w-4 shrink-0" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Поиск по диалогам"
            className="w-full !border-0 !bg-transparent !p-0 text-ds-ink !shadow-none placeholder:text-ds-muted2 focus:outline-none focus:!ring-0"
          />
        </label>
      </div>
      <nav className="min-h-0 flex-1 overflow-y-auto px-2 pb-4" aria-label="Диалоги">
        {groups.length === 0 && (
          <p className="px-3 py-6 text-center text-xs text-ds-muted2">{query ? 'Ничего не нашлось' : 'Диалогов пока нет'}</p>
        )}
        {groups.map((g) => (
          <div key={g.title} className="mt-3 first:mt-1">
            <div className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-ds-muted2">{g.title}</div>
            {g.items.map((t) => (
              <div
                key={t.id}
                className={cn(
                  'group flex items-center rounded-xl pr-1 transition',
                  t.id === activeId ? 'bg-ds-panel2 text-ds-ink' : 'text-ds-muted hover:bg-ds-panel2/60 hover:text-ds-ink',
                )}
              >
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onSelect(t.id)}
                  className="min-w-0 flex-1 truncate px-3 py-2 text-left text-sm"
                  title={t.title}
                >
                  {t.title}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Удалить диалог «${t.title}»`}
                  onClick={() => {
                    if (window.confirm('Удалить диалог вместе с вложениями?')) onDelete(t.id)
                  }}
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-ds-muted2 opacity-0 transition hover:bg-ds-panel hover:text-ds-danger group-hover:opacity-100 focus:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        ))}
      </nav>
    </aside>
  )
}

export function AssistantPage() {
  const qc = useQueryClient()
  const { user } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  // Тот же диалог, что в мини-окне: «Развернуть» продолжает разговор, а не начинает новый.
  const shared = useSharedAssistantChat()
  const own = useAssistantChat(searchParams.get('thread'), !shared)
  const chat = shared ?? own
  const setSharedThread = chat.setThreadId
  const wanted = searchParams.get('thread')
  useEffect(() => {
    if (wanted) setSharedThread(wanted)
  }, [wanted, setSharedThread])
  const { status, threads, thread, threadId, setThreadId, uploads, busy, messages, jobs, pending, live } = chat
  const { exporting, onExport } = useExport()
  const [dragging, setDragging] = useState(false)
  // Список диалогов по умолчанию скрыт — открывается кнопкой слева вверху.
  const [sidebar, setSidebar] = useState(() => localStorage.getItem(SIDEBAR_KEY) === 'open')
  const [corrections, setCorrections] = useState(false)
  const canReview = !!status.data?.can_review
  const pendingFixes = useQuery({
    queryKey: assistantKeys.memory('proposed'),
    queryFn: () => assistantApi.memory('proposed'),
    enabled: canReview,
    staleTime: 60_000,
  })
  const fixCount = pendingFixes.data?.items.length ?? 0
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const dragDepth = useRef(0)
  const { ref: fillRef, height } = useFillHeight<HTMLDivElement>()

  useEffect(() => {
    localStorage.setItem(SIDEBAR_KEY, sidebar ? 'open' : 'closed')
  }, [sidebar])

  // ?thread= — открыть диалог из мини-окна («Развернуть»); после открытия параметр убираем.
  useEffect(() => {
    if (searchParams.get('thread')) {
      const next = new URLSearchParams(searchParams)
      next.delete('thread')
      setSearchParams(next, { replace: true })
    }
  }, [searchParams, setSearchParams])

  // Прокрутка вниз при новых сообщениях и во время стрима.
  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: live?.text ? 'auto' : 'smooth' })
  }, [messages.length, live?.text, live?.displays.length, pending])

  const deleteThread = useMutation({
    mutationFn: assistantApi.deleteThread,
    onSuccess: (_, id) => {
      qc.invalidateQueries({ queryKey: assistantKeys.threads })
      if (id === threadId) setThreadId(null)
    },
  })
  const newChat = chat.newChat
  const send = (text?: string) => void chat.send(text)

  const dropHandlers = {
    onDragEnter: (e: DragEvent) => {
      if (!e.dataTransfer.types.includes('Files')) return
      dragDepth.current += 1
      setDragging(true)
    },
    onDragLeave: () => {
      dragDepth.current = Math.max(0, dragDepth.current - 1)
      if (!dragDepth.current) setDragging(false)
    },
    onDragOver: (e: DragEvent) => {
      if (e.dataTransfer.types.includes('Files')) e.preventDefault()
    },
    onDrop: (e: DragEvent) => {
      e.preventDefault()
      dragDepth.current = 0
      setDragging(false)
      if (e.dataTransfer.files.length) uploads.addFiles(e.dataTransfer.files)
    },
  }

  if (status.isLoading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center text-ds-muted">
        <Loader2 className="h-5 w-5 animate-spin" />
      </div>
    )
  }
  if (!status.data?.enabled) {
    return (
      <div className="flex min-h-[60vh] flex-col items-center justify-center gap-3 px-6 text-center">
        <Avatar />
        <div className="text-lg font-semibold text-ds-ink">Ассистент пока выключен</div>
        <p className="max-w-md text-sm text-ds-muted">Администратор включит его после проверки. Пока вопросы по платформе задавайте команде.</p>
      </div>
    )
  }

  const examples = status.data.examples ?? []
  const empty = !threadId || (!messages.length && !pending && !thread.isLoading)
  const title = threads.data?.find((t) => t.id === threadId)?.title

  const composer = (large: boolean) => (
    <Composer
      ref={chat.composerRef}
      value={chat.input}
      onChange={chat.setInput}
      onSubmit={() => send()}
      onStop={chat.stop}
      busy={busy}
      uploads={uploads}
      size={large ? 'large' : 'normal'}
      context={chat.context.map((item, i) => ({
        item,
        onRemove: () => chat.setContext((prev) => prev.filter((_, j) => j !== i)),
      }))}
      onAddContext={(item) => chat.addContext([item])}
    />
  )

  return (
    <div
      ref={fillRef}
      style={height ? { height } : undefined}
      className="relative flex min-h-[480px] w-full overflow-hidden bg-ds-bg"
      {...dropHandlers}
    >
      {sidebar && (
        <div className="hidden md:block">
          <ThreadList
            threads={threads.data ?? []}
            activeId={threadId}
            busy={busy}
            onSelect={setThreadId}
            onDelete={(id) => deleteThread.mutate(id)}
            onNew={newChat}
            onClose={() => setSidebar(false)}
          />
        </div>
      )}

      <section className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-1 px-3">
          {!sidebar && (
            <button
              type="button"
              onClick={() => setSidebar(true)}
              className="hidden h-9 w-9 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink md:flex"
              aria-label="Показать список диалогов"
              title="Диалоги"
            >
              <PanelLeftOpen className="h-[18px] w-[18px]" />
            </button>
          )}
          <button
            type="button"
            onClick={newChat}
            disabled={busy}
            className={cn(
              'h-9 w-9 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink disabled:opacity-40',
              sidebar ? 'flex md:hidden' : 'flex',
            )}
            aria-label="Новый диалог"
            title="Новый диалог"
          >
            <SquarePen className="h-[18px] w-[18px]" />
          </button>
          <div className="ml-1 min-w-0 flex-1 truncate text-sm font-medium text-ds-ink">
            {empty ? 'ИИ-ассистент' : title}
          </div>
          {canReview && (
            <button
              type="button"
              onClick={() => setCorrections(true)}
              className="relative flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink"
              title="Поправки «как правильно» от команды"
            >
              <MessageSquareWarning className="h-[18px] w-[18px]" />
              <span className="hidden sm:inline">Поправки</span>
              {fixCount > 0 && (
                <span className="rounded-full bg-ds-accent px-1.5 text-[11px] font-semibold text-black">{fixCount}</span>
              )}
            </button>
          )}
        </header>
        {corrections && <CorrectionsPanel onClose={() => setCorrections(false)} />}

        {empty ? (
          <div className="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-4 pb-10">
            <div className="w-full max-w-[760px]">
              <div className="mb-8 flex flex-col items-center text-center">
                <div className="mb-5 scale-150"><Avatar /></div>
                <h1 className="text-[28px] font-semibold tracking-tight text-ds-ink sm:text-[32px]">{greeting(user?.name)}</h1>
                <p className="mt-2 max-w-lg text-[15px] text-ds-muted">
                  Спросите про учеников, Telegram-чаты, встречи, задачи или финансы — отвечу по данным платформы
                  в пределах ваших прав. Через «+» можно приложить файл, фото или ученика из платформы.
                </p>
              </div>
              {composer(true)}
              <div className="mt-6 grid gap-2 sm:grid-cols-2">
                {examples.map((e) => {
                  const Icon = suggestionIcon(e)
                  return (
                    <button
                      key={e}
                      type="button"
                      onClick={() => send(e)}
                      className="group flex items-start gap-3 rounded-card border border-ds-line bg-ds-panel/50 px-4 py-3 text-left text-sm text-ds-muted transition hover:border-ds-accent/50 hover:bg-ds-panel hover:text-ds-ink"
                    >
                      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-ds-accentText" />
                      <span>{e}</span>
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        ) : (
          <>
            <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
              <div className="mx-auto w-full max-w-[780px] px-4 pb-8 pt-4">
                <ChatMessages
                  messages={messages}
                  jobs={jobs}
                  pending={pending}
                  live={live}
                  threadId={threadId}
                  loading={thread.isLoading}
                  canExport={!!status.data?.can_export}
                  onExport={onExport}
                  exporting={exporting}
                />
              </div>
            </div>
            <div className="shrink-0 bg-gradient-to-t from-ds-bg via-ds-bg to-transparent px-4 pb-3 pt-2">
              <div className="mx-auto w-full max-w-[780px]">
                {composer(false)}
                <p className="mt-2 text-center text-[11px] text-ds-muted2">
                  Ассистент может ошибаться. Важные цифры проверяйте в блоке «Как посчитано».
                </p>
              </div>
            </div>
          </>
        )}
      </section>

      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-30 flex items-center justify-center bg-ds-bg/80 backdrop-blur-sm">
          <div className="flex flex-col items-center gap-3 rounded-card border-2 border-dashed border-ds-accent/70 bg-ds-panel px-12 py-10 text-center">
            <ImagePlus className="h-9 w-9 text-ds-accentText" />
            <div className="text-base font-semibold text-ds-ink">Отпустите, чтобы прикрепить</div>
            <div className="text-sm text-ds-muted">Фото, PDF, DOCX, XLSX, TXT — до 10 файлов</div>
          </div>
        </div>
      )}
    </div>
  )
}

export default AssistantPage
