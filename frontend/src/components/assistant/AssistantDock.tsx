import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Maximize2, SquarePen, X } from 'lucide-react'
import { assistantApi, type AssistantContextItem } from '@/api/assistant'
import { useAuth } from '@/contexts/AuthContext'
import { cn } from '@/lib/utils'
import { Avatar, ChatMessages, SparkIcon, useExport } from './ChatThread'
import { Composer } from './Composer'
import { useAssistantChat, type AssistantChat } from './useAssistantChat'

const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const STUDENT_PATH = new RegExp(`/students/(${UUID})`, 'i')

interface DockApi {
  /** Открыть мини-окно и прикрепить объекты (например, выделенный текст). */
  openWith: (items: AssistantContextItem[]) => void
  open: () => void
}

interface DockState {
  enabled: boolean
  open: boolean
  setOpen: (open: boolean) => void
  queued: AssistantContextItem[] | null
  takeQueued: () => void
  chat: AssistantChat
  api: DockApi
}

const DockContext = createContext<DockState | null>(null)

/** Вызвать ассистента со своей страницы: `useAssistantDock()?.openWith([...])`. */
export function useAssistantDock(): DockApi | null {
  const state = useContext(DockContext)
  return state?.enabled ? state.api : null
}

/** Общий чат мини-окна — полная страница ассистента показывает тот же диалог («Развернуть»). */
export function useSharedAssistantChat(): AssistantChat | null {
  const state = useContext(DockContext)
  return state?.enabled ? state.chat : null
}

/**
 * Состояние мини-окна на уровне всего приложения: диалог не теряется при переходах
 * между страницами и между оболочками (CRM и кабинет). Рисует окно AssistantDockProvider
 * внутри оболочки — там объявлены токены темы.
 */
export function AssistantDockRoot({ children }: { children: ReactNode }) {
  const { can, user } = useAuth()
  const allowed = !!user && can('assistant', 'view')
  const chat = useAssistantChat(null, allowed)
  const enabled = allowed && !!chat.status.data?.enabled
  const [open, setOpen] = useState(false)
  const [queued, setQueued] = useState<AssistantContextItem[] | null>(null)
  const takeQueued = useCallback(() => setQueued(null), [])
  const api = useMemo<DockApi>(() => ({
    openWith: (items) => {
      setQueued(items)
      setOpen(true)
    },
    open: () => setOpen(true),
  }), [])
  const value = useMemo(
    () => ({ enabled, open, setOpen, queued, takeQueued, chat, api }),
    [enabled, open, queued, takeQueued, chat, api],
  )
  return <DockContext.Provider value={value}>{children}</DockContext.Provider>
}

/** Что открыто сейчас: страница и, если это карточка ученика, сам ученик (проверка прав — на сервере). */
function usePageContext(pageTitle: string, enabled: boolean) {
  const location = useLocation()
  const studentId = location.pathname.match(STUDENT_PATH)?.[1] ?? null
  const student = useQuery({
    queryKey: ['assistant', 'context-student', studentId],
    queryFn: () => assistantApi.contextStudent(studentId!),
    enabled: enabled && !!studentId,
    staleTime: 5 * 60_000,
    retry: false,
  })
  return useMemo(() => {
    const page: AssistantContextItem = { kind: 'page', path: location.pathname, title: pageTitle }
    return { page, student: student.data ?? null }
  }, [location.pathname, pageTitle, student.data])
}

function suggestionsFor(student: AssistantContextItem | null, fallback: string[]) {
  if (student) {
    // Имя без служебных пометок вроде «[ТЕСТ]»; ФИО в базе — «Фамилия Имя Отчество».
    const words = student.title.replace(/\[[^\]]*\]/g, ' ').trim().split(/\s+/)
    const first = words[1] ?? words[0] ?? 'ученика'
    return [`${first} — что нового? Кратко по сообщениям и встречам`, `${first} — какие задачи просрочены?`, `${first} — конспект последней встречи`]
  }
  return fallback.slice(0, 3)
}

/** Плавающая кнопка ассистента и мини-окно чата — в каждой оболочке (CRM и кабинет), на всех страницах. */
export function AssistantDockProvider({ pageTitle, children }: { pageTitle: string; children: ReactNode }) {
  const state = useContext(DockContext)
  const location = useLocation()
  // На полной странице ассистента кнопка не нужна — там уже весь чат.
  const onAssistantPage = /^\/(workspace\/)?assistant(\/|$)/.test(location.pathname)
  // Стабильная ссылка: иначе эффект фокуса в окне срабатывал бы на каждой отрисовке.
  const setOpenState = state?.setOpen
  const close = useCallback(() => setOpenState?.(false), [setOpenState])
  if (!state?.enabled || onAssistantPage) return <>{children}</>
  const { open, setOpen, queued, takeQueued, chat, api } = state
  return (
    <>
      {children}
      <SelectionAsk onAsk={(item) => api.openWith([item])} pageTitle={pageTitle} disabled={open} />
      {open ? (
        <DockPanel chat={chat} pageTitle={pageTitle} queued={queued} onQueuedTaken={takeQueued} onClose={close} />
      ) : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Открыть ассистента"
          title="Ассистент"
          className="group fixed bottom-5 right-5 z-40 flex h-14 w-14 items-center justify-center rounded-full bg-ds-accent text-black shadow-[0_12px_32px_-8px_rgba(0,0,0,0.5)] ring-4 ring-ds-bg/60 transition hover:scale-105 active:scale-95"
        >
          <SparkIcon className="h-6 w-6 transition group-hover:rotate-12" />
          {chat.busy && (
            <span className="absolute right-0.5 top-0.5 h-3 w-3 animate-pulse rounded-full bg-ds-ink ring-2 ring-ds-accent" aria-hidden />
          )}
        </button>
      )}
    </>
  )
}

function DockPanel({ chat, pageTitle, queued, onQueuedTaken, onClose }: {
  chat: AssistantChat
  pageTitle: string
  queued: AssistantContextItem[] | null
  onQueuedTaken: () => void
  onClose: () => void
}) {
  const navigate = useNavigate()
  const location = useLocation()
  // «Развернуть» ведёт на полную страницу ассистента в той же оболочке: кабинет или CRM.
  const fullPath = location.pathname.startsWith('/workspace') ? '/workspace/assistant' : '/assistant'
  const { exporting, onExport } = useExport()
  const { page, student } = usePageContext(pageTitle, true)
  const scrollRef = useRef<HTMLDivElement | null>(null)
  // Открытая страница прикрепляется сама; крестик убирает её до перехода на другую страницу.
  const [dismissed, setDismissed] = useState<string | null>(null)
  const auto: AssistantContextItem | null = dismissed === page.path ? null : (student ?? page)

  const { addContext, composerRef } = chat
  useEffect(() => {
    if (queued?.length) {
      addContext(queued)
      onQueuedTaken()
      setTimeout(() => composerRef.current?.focus(), 0)
    }
  }, [queued, addContext, composerRef, onQueuedTaken])

  useEffect(() => {
    setTimeout(() => composerRef.current?.focus(), 50)
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [composerRef, onClose])

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: chat.live?.text ? 'auto' : 'smooth' })
  }, [chat.messages.length, chat.live?.text, chat.live?.displays.length, chat.pending])

  const explicit = chat.context
  const autoShown = auto && !explicit.some((c) => c.kind === auto.kind && (c.id ?? c.path) === (auto.id ?? auto.path))
  const contextRows = [
    ...(autoShown && auto ? [{ item: auto, onRemove: () => setDismissed(page.path ?? null) }] : []),
    ...explicit.map((item, i) => ({
      item,
      onRemove: () => chat.setContext((prev) => prev.filter((_, j) => j !== i)),
    })),
  ]
  const send = (text?: string) => void chat.send(text, autoShown && auto ? [auto] : [])
  const empty = !chat.threadId || (!chat.messages.length && !chat.pending && !chat.thread.isLoading)
  const title = chat.threads.data?.find((t) => t.id === chat.threadId)?.title
  const suggestions = [student, page].filter(Boolean) as AssistantContextItem[]

  return (
    <div
      role="dialog"
      aria-label="Ассистент"
      className={cn('fixed inset-0 z-50 flex flex-col overflow-hidden bg-ds-bg shadow-[0_24px_80px_-12px_rgba(0,0,0,0.55)] sm:inset-auto sm:bottom-5 sm:right-5 sm:h-[min(680px,calc(100vh-40px))] sm:w-[420px] sm:rounded-[26px] sm:border sm:border-ds-line animate-in fade-in-0 slide-in-from-bottom-4 duration-200')}
    >
      <header className="flex h-14 shrink-0 items-center gap-2 border-b border-ds-line/70 px-3">
        <Avatar className="h-7 w-7" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-ds-ink">{empty ? 'Ассистент' : title || 'Ассистент'}</div>
          <div className="truncate text-[11px] text-ds-muted2">{student ? `Открыт ученик: ${student.title}` : pageTitle}</div>
        </div>
        <HeaderButton label="Новый диалог" onClick={chat.newChat} disabled={chat.busy}>
          <SquarePen className="h-4 w-4" />
        </HeaderButton>
        <HeaderButton
          label="Развернуть на весь экран"
          onClick={() => {
            onClose()
            navigate(fullPath)
          }}
        >
          <Maximize2 className="h-4 w-4" />
        </HeaderButton>
        <HeaderButton label="Закрыть" onClick={onClose}>
          <X className="h-4 w-4" />
        </HeaderButton>
      </header>

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        {empty ? (
          <div className="flex h-full flex-col justify-end px-4 pb-3">
            <div className="mb-4 flex flex-col items-center text-center">
              <Avatar className="mb-3 h-11 w-11" />
              <div className="text-lg font-semibold text-ds-ink">Чем помочь?</div>
              <p className="mt-1 max-w-[300px] text-[13px] text-ds-muted">
                {student
                  ? `Ассистент видит, что открыт ${student.title}. Спросите про него — или про что угодно ещё.`
                  : 'Спросите про учеников, чаты, встречи, задачи. Выделите текст на странице — и спросите про него.'}
              </p>
            </div>
            <div className="flex flex-col gap-1.5">
              {suggestionsFor(student, chat.status.data?.examples ?? []).map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => send(q)}
                  className="rounded-2xl border border-ds-line bg-ds-panel/50 px-3.5 py-2.5 text-left text-[13px] text-ds-muted transition hover:border-ds-accent/50 hover:text-ds-ink"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="px-4 pb-4 pt-4">
            <ChatMessages
              compact
              messages={chat.messages}
              jobs={chat.jobs}
              pending={chat.pending}
              live={chat.live}
              threadId={chat.threadId}
              loading={chat.thread.isLoading}
              canExport={!!chat.status.data?.can_export}
              onExport={onExport}
              exporting={exporting}
            />
          </div>
        )}
      </div>

      <div className="shrink-0 px-3 pb-3 pt-1">
        <Composer
          ref={chat.composerRef}
          value={chat.input}
          onChange={chat.setInput}
          onSubmit={() => send()}
          onStop={chat.stop}
          busy={chat.busy}
          uploads={chat.uploads}
          size="compact"
          placeholder="Спросите ассистента"
          context={contextRows}
          onAddContext={(item) => chat.addContext([item])}
          suggestions={suggestions}
        />
      </div>
    </div>
  )
}

function HeaderButton({ label, onClick, disabled, children }: {
  label: string
  onClick: () => void
  disabled?: boolean
  children: ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-ds-muted transition hover:bg-ds-panel2 hover:text-ds-ink disabled:opacity-40"
    >
      {children}
    </button>
  )
}

/** Выделили текст на странице — рядом появляется «Спросить ассистента». */
function SelectionAsk({ onAsk, pageTitle, disabled }: {
  onAsk: (item: AssistantContextItem) => void
  pageTitle: string
  disabled?: boolean
}) {
  const location = useLocation()
  const [sel, setSel] = useState<{ text: string; x: number; y: number } | null>(null)

  const read = useCallback(() => {
    const s = window.getSelection()
    const text = s?.toString().trim() ?? ''
    if (!s || s.rangeCount === 0 || text.length < 3) return setSel(null)
    const node = s.anchorNode instanceof Element ? s.anchorNode : s.anchorNode?.parentElement
    // Только в содержимом страницы; не в полях ввода и не в самом ассистенте.
    if (!node?.closest('[data-assistant-scope]') || node.closest('input, textarea, [contenteditable="true"], [role="dialog"]')) {
      return setSel(null)
    }
    const rect = s.getRangeAt(0).getBoundingClientRect()
    if (!rect.width && !rect.height) return setSel(null)
    setSel({ text: text.slice(0, 4000), x: rect.left + rect.width / 2, y: rect.top })
  }, [])

  useEffect(() => {
    if (disabled) {
      setSel(null)
      return
    }
    const onUp = () => setTimeout(read, 0)
    const onDown = (e: MouseEvent) => {
      if (!(e.target as Element)?.closest?.('[data-selection-ask]')) setSel(null)
    }
    const hide = () => setSel(null)
    document.addEventListener('mouseup', onUp)
    document.addEventListener('keyup', onUp)
    document.addEventListener('mousedown', onDown)
    window.addEventListener('scroll', hide, true)
    return () => {
      document.removeEventListener('mouseup', onUp)
      document.removeEventListener('keyup', onUp)
      document.removeEventListener('mousedown', onDown)
      window.removeEventListener('scroll', hide, true)
    }
  }, [read, disabled])

  useEffect(() => setSel(null), [location.pathname])

  if (!sel) return null
  const top = Math.max(8, sel.y - 44)
  const left = Math.min(Math.max(8, sel.x - 95), window.innerWidth - 198)
  return (
    <button
      type="button"
      data-selection-ask
      onClick={() => {
        onAsk({ kind: 'selection', text: sel.text, title: pageTitle, path: location.pathname })
        window.getSelection()?.removeAllRanges()
        setSel(null)
      }}
      style={{ top, left }}
      className={cn(
        'fixed z-50 flex h-9 w-[190px] items-center justify-center gap-2 rounded-full bg-ds-ink px-3 text-[13px] font-medium text-ds-bg',
        'shadow-[0_10px_30px_-8px_rgba(0,0,0,0.5)] transition hover:opacity-90 animate-in fade-in-0 zoom-in-95',
      )}
    >
      <SparkIcon className="h-4 w-4 text-ds-accent" />
      Спросить ассистента
    </button>
  )
}
