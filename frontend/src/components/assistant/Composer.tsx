import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertCircle, ArrowLeft, ArrowUp, FileText, Loader2, Paperclip, Plus, Search, Square, User, UserRound, X,
} from 'lucide-react'
import { assistantApi, type AssistantAttachment, type AssistantContextItem } from '@/api/assistant'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/primitives/popover'
import { cn } from '@/lib/utils'
import { FileIcon, formatSize } from './Attachments'
import { ContextChip, contextLabel } from './ChatThread'

export const ACCEPT = 'image/jpeg,image/png,image/webp,image/gif,.pdf,.docx,.xlsx,.txt,.csv,.md'
export const MAX_FILES = 10
const MAX_IMAGE = 10 * 1024 * 1024
const MAX_DOC = 15 * 1024 * 1024

export interface UploadItem {
  key: string
  file: File
  preview: string | null
  progress: number
  status: 'uploading' | 'done' | 'error'
  error?: string
  attachment?: AssistantAttachment
}

let seq = 0

function isImage(file: File) {
  return file.type.startsWith('image/')
}

/** Загрузки к ещё не отправленному вопросу: сразу на сервер, с прогрессом и отменой. */
export function useUploads() {
  const [items, setItems] = useState<UploadItem[]>([])
  const controllers = useRef(new Map<string, AbortController>())

  const patch = (key: string, data: Partial<UploadItem>) =>
    setItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...data } : it)))

  const itemsRef = useRef<UploadItem[]>(items)
  itemsRef.current = items

  const addFiles = useCallback((files: FileList | File[]) => {
    const room = Math.max(0, MAX_FILES - itemsRef.current.length)
    const next: UploadItem[] = []
    for (const file of Array.from(files).slice(0, room)) {
      const key = `u${++seq}`
      const tooBig = file.size > (isImage(file) ? MAX_IMAGE : MAX_DOC)
      next.push({
        key,
        file,
        preview: isImage(file) ? URL.createObjectURL(file) : null,
        progress: 0,
        status: tooBig ? 'error' : 'uploading',
        error: tooBig ? `Больше ${isImage(file) ? 10 : 15} МБ` : undefined,
      })
    }
    if (!next.length) return
    itemsRef.current = [...itemsRef.current, ...next]
    setItems((prev) => [...prev, ...next])
    for (const item of next) {
      if (item.status !== 'uploading') continue
      const controller = new AbortController()
      controllers.current.set(item.key, controller)
      assistantApi
        .uploadAttachment(item.file, (progress) => patch(item.key, { progress }), controller.signal)
        .then((attachment) => patch(item.key, { status: 'done', progress: 100, attachment }))
        .catch((e: unknown) => {
          if (controller.signal.aborted) return
          const detail = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail
          patch(item.key, { status: 'error', error: detail ?? 'Не загрузилось' })
        })
        .finally(() => controllers.current.delete(item.key))
    }
  }, [])

  const remove = useCallback((key: string) => {
    controllers.current.get(key)?.abort()
    setItems((prev) => {
      const it = prev.find((x) => x.key === key)
      if (it?.preview) URL.revokeObjectURL(it.preview)
      return prev.filter((x) => x.key !== key)
    })
  }, [])

  /** Очистить после отправки. Превью фото не отзываем: они ещё видны в отправленном сообщении. */
  const clear = useCallback(() => setItems([]), [])

  return {
    items,
    addFiles,
    remove,
    clear,
    uploading: items.some((i) => i.status === 'uploading'),
    ready: items.filter((i) => i.status === 'done' && i.attachment).map((i) => i.attachment!),
  }
}

export type Uploads = ReturnType<typeof useUploads>

function Chip({ item, onRemove }: { item: UploadItem; onRemove: () => void }) {
  const failed = item.status === 'error'
  if (item.preview) {
    return (
      <div className="group relative h-16 w-16 shrink-0">
        <img
          src={item.preview}
          alt={item.file.name}
          className={cn('h-16 w-16 rounded-2xl object-cover ring-1 ring-ds-line', failed && 'opacity-40')}
        />
        {item.status === 'uploading' && (
          <div className="absolute inset-0 flex items-center justify-center rounded-2xl bg-black/45 text-[11px] font-semibold text-white">
            {item.progress > 0 && item.progress < 100 ? `${item.progress}%` : <Loader2 className="h-4 w-4 animate-spin" />}
          </div>
        )}
        {failed && (
          <div className="absolute inset-0 flex items-center justify-center" title={item.error}>
            <AlertCircle className="h-5 w-5 text-ds-danger" />
          </div>
        )}
        <RemoveButton onClick={onRemove} />
      </div>
    )
  }
  return (
    <div
      className={cn(
        'group relative flex h-16 w-56 shrink-0 items-center gap-2.5 rounded-2xl border bg-ds-panel2/60 px-2.5',
        failed ? 'border-ds-danger/50' : 'border-ds-line',
      )}
      title={item.error}
    >
      {item.status === 'uploading' ? (
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-ds-panel">
          <Loader2 className="h-4 w-4 animate-spin text-ds-muted" />
        </div>
      ) : (
        <FileIcon name={item.file.name} />
      )}
      <div className="min-w-0 flex-1">
        <div className="truncate text-[13px] font-medium text-ds-ink">{item.file.name}</div>
        <div className={cn('truncate text-[11px]', failed ? 'text-ds-danger' : 'text-ds-muted')}>
          {failed ? item.error : item.status === 'uploading' ? `Загрузка ${item.progress}%` : formatSize(item.file.size)}
        </div>
      </div>
      <RemoveButton onClick={onRemove} />
    </div>
  )
}

function RemoveButton({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label="Убрать вложение"
      className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-ds-ink text-ds-bg opacity-90 shadow ring-2 ring-ds-panel transition hover:opacity-100 sm:opacity-0 sm:group-hover:opacity-100"
    >
      <X className="h-3 w-3" />
    </button>
  )
}

export interface ComposerHandle {
  focus: () => void
}

interface ComposerProps {
  value: string
  onChange: (v: string) => void
  onSubmit: () => void
  onStop: () => void
  busy: boolean
  uploads: Uploads
  placeholder?: string
  size?: 'large' | 'normal' | 'compact'
  /** Прикреплённые объекты платформы (ученик, страница, выделенный текст). */
  context?: { item: AssistantContextItem; onRemove: () => void }[]
  onAddContext?: (item: AssistantContextItem) => void
  /** Что предложить первым в «Из платформы»: текущая страница, открытый ученик. */
  suggestions?: AssistantContextItem[]
}

/** Поле ввода в стиле ChatGPT: авто-высота, скрепка, вставка фото из буфера, превью вложений. */
export const Composer = forwardRef<ComposerHandle, ComposerProps>(function Composer(
  { value, onChange, onSubmit, onStop, busy, uploads, placeholder, size = 'normal', context = [], onAddContext, suggestions = [] },
  ref,
) {
  const textRef = useRef<HTMLTextAreaElement | null>(null)
  const fileRef = useRef<HTMLInputElement | null>(null)
  useImperativeHandle(ref, () => ({ focus: () => textRef.current?.focus() }))

  useEffect(() => {
    const el = textRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, size === 'compact' ? 160 : 220)}px`
  }, [value, size])

  const canSend = !busy && !uploads.uploading && value.trim().length > 0

  return (
    <div
      className={cn(
        'border border-ds-line bg-ds-panel transition focus-within:border-ds-muted2/70',
        size === 'compact' ? 'rounded-[22px]' : 'rounded-[28px] shadow-[0_10px_40px_-12px_rgba(0,0,0,0.25)]',
        size === 'large' && 'shadow-[0_16px_50px_-14px_rgba(0,0,0,0.35)]',
      )}
    >
      {context.length > 0 && (
        <div className={cn('flex flex-wrap gap-1.5 px-3', uploads.items.length ? 'pt-3' : 'pt-3 pb-0.5')}>
          {context.map(({ item, onRemove }, i) => <ContextChip key={`${item.kind}-${i}`} item={item} onRemove={onRemove} />)}
        </div>
      )}
      {uploads.items.length > 0 && (
        <div className={cn('flex gap-2.5 overflow-x-auto px-4 pb-1', context.length ? 'pt-2.5' : 'pt-4')}>
          {uploads.items.map((item) => (
            <Chip key={item.key} item={item} onRemove={() => uploads.remove(item.key)} />
          ))}
        </div>
      )}
      <textarea
        ref={textRef}
        value={value}
        rows={1}
        maxLength={4000}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault()
            if (canSend) onSubmit()
          }
        }}
        onPaste={(e) => {
          const files = Array.from(e.clipboardData.files)
          if (files.length) {
            e.preventDefault()
            uploads.addFiles(files)
          }
        }}
        placeholder={placeholder ?? 'Спросите что угодно о платформе'}
        aria-label="Вопрос ассистенту"
        className={cn(
          // !-классы: общие стили полей ввода платформы красят фон и рамку.
          'block w-full resize-none !rounded-none !border-0 !bg-transparent px-5 text-ds-ink !shadow-none placeholder:text-ds-muted2 focus:outline-none focus:!ring-0',
          size === 'large' ? 'min-h-[64px] pt-5 text-base' : size === 'compact' ? 'min-h-[44px] px-4 pt-3 text-[14px]' : 'min-h-[52px] pt-4 text-[15px]',
        )}
      />
      <div className={cn('flex items-center gap-2', size === 'compact' ? 'px-2 pb-2' : 'px-3 pb-3')}>
        <input
          ref={fileRef}
          type="file"
          multiple
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => {
            if (e.target.files?.length) uploads.addFiles(e.target.files)
            e.target.value = ''
          }}
        />
        <PlusMenu
          onUpload={() => fileRef.current?.click()}
          canUpload={uploads.items.length < MAX_FILES}
          onAddContext={onAddContext}
          suggestions={suggestions}
          compact={size === 'compact'}
        />
        <div className="flex-1" />
        {uploads.uploading && <span className="text-xs text-ds-muted">Загружаю файлы…</span>}
        {busy ? (
          <button
            type="button"
            onClick={onStop}
            aria-label="Остановить"
            className="flex h-9 w-9 items-center justify-center rounded-full bg-ds-ink text-ds-bg transition hover:opacity-85"
          >
            <Square className="h-3.5 w-3.5 fill-current" />
          </button>
        ) : (
          <button
            type="button"
            onClick={onSubmit}
            disabled={!canSend}
            aria-label="Отправить"
            className="flex h-9 w-9 items-center justify-center rounded-full bg-ds-accent text-black transition hover:brightness-95 disabled:bg-ds-panel2 disabled:text-ds-muted2"
          >
            <ArrowUp className="h-[18px] w-[18px]" strokeWidth={2.5} />
          </button>
        )}
      </div>
    </div>
  )
})

const KIND_ICON = { student: User, staff: UserRound, page: FileText, selection: FileText } as const

/** Кнопка «+» как в ChatGPT/Claude: загрузить файл или прикрепить объект платформы. */
function PlusMenu({ onUpload, canUpload, onAddContext, suggestions, compact }: {
  onUpload: () => void
  canUpload: boolean
  onAddContext?: (item: AssistantContextItem) => void
  suggestions: AssistantContextItem[]
  compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [view, setView] = useState<'menu' | 'platform'>('menu')
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query.trim()), 250)
    return () => clearTimeout(t)
  }, [query])
  const results = useQuery({
    queryKey: ['assistant', 'context-search', debounced],
    queryFn: () => assistantApi.contextSearch(debounced),
    enabled: open && view === 'platform',
    staleTime: 30_000,
  })
  const pick = (item: AssistantContextItem) => {
    onAddContext?.(item)
    setOpen(false)
  }
  const close = (next: boolean) => {
    setOpen(next)
    if (!next) {
      setView('menu')
      setQuery('')
    }
  }
  const itemClass = 'flex w-full items-center gap-3 rounded-xl px-2.5 py-2 text-left text-sm text-ds-ink transition hover:bg-ds-panel2 disabled:opacity-40'
  return (
    <Popover open={open} onOpenChange={close}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label="Добавить файл или объект платформы"
          title="Добавить"
          className={cn(
            'flex items-center justify-center rounded-full text-ds-muted transition hover:bg-ds-panel2 hover:text-ds-ink data-[state=open]:bg-ds-panel2 data-[state=open]:text-ds-ink',
            compact ? 'h-8 w-8' : 'h-9 w-9',
          )}
        >
          <Plus className="h-5 w-5" />
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        className="w-80 rounded-2xl border-ds-line bg-ds-panel p-1.5 text-ds-ink shadow-[0_18px_50px_-12px_rgba(0,0,0,0.45)]"
        onOpenAutoFocus={(e) => e.preventDefault()}
      >
        {view === 'menu' ? (
          <div className="flex flex-col">
            <button type="button" className={itemClass} disabled={!canUpload} onClick={() => { setOpen(false); onUpload() }}>
              <Paperclip className="h-4 w-4 text-ds-muted" />
              <span className="flex-1">
                Загрузить файл или фото
                <span className="block text-xs text-ds-muted2">PDF, DOCX, XLSX, TXT, JPG, PNG</span>
              </span>
            </button>
            {onAddContext && (
              <button type="button" className={itemClass} onClick={() => setView('platform')}>
                <Search className="h-4 w-4 text-ds-muted" />
                <span className="flex-1">
                  Из платформы
                  <span className="block text-xs text-ds-muted2">Ученик, сотрудник, эта страница</span>
                </span>
              </button>
            )}
            {onAddContext && suggestions.length > 0 && (
              <>
                <div className="mx-2.5 my-1 border-t border-ds-line" />
                {suggestions.map((s, i) => {
                  const Icon = KIND_ICON[s.kind]
                  return (
                    <button key={i} type="button" className={itemClass} onClick={() => pick(s)}>
                      <Icon className="h-4 w-4 text-ds-accentText" />
                      <span className="min-w-0 flex-1 truncate">
                        {s.kind === 'page' ? 'Эта страница' : contextLabel(s)}
                        <span className="block truncate text-xs text-ds-muted2">
                          {s.kind === 'page' ? s.title : s.subtitle || 'Открыт сейчас'}
                        </span>
                      </span>
                    </button>
                  )
                })}
              </>
            )}
          </div>
        ) : (
          <div className="flex flex-col">
            <div className="flex items-center gap-1 px-1 pb-1">
              <button
                type="button"
                onClick={() => setView('menu')}
                aria-label="Назад"
                className="flex h-8 w-8 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink"
              >
                <ArrowLeft className="h-4 w-4" />
              </button>
              <label className="flex flex-1 items-center gap-2 rounded-xl bg-ds-panel2/70 px-2.5 py-1.5">
                <Search className="h-4 w-4 shrink-0 text-ds-muted2" />
                <input
                  autoFocus
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Ученик или сотрудник"
                  className="w-full !border-0 !bg-transparent !p-0 text-sm text-ds-ink !shadow-none placeholder:text-ds-muted2 focus:outline-none focus:!ring-0"
                />
              </label>
            </div>
            <div className="max-h-72 overflow-y-auto">
              {!query && suggestions.map((s, i) => {
                const Icon = KIND_ICON[s.kind]
                return (
                  <button key={`s${i}`} type="button" className={itemClass} onClick={() => pick(s)}>
                    <Icon className="h-4 w-4 text-ds-accentText" />
                    <span className="min-w-0 flex-1 truncate">{s.kind === 'page' ? `Эта страница · ${s.title}` : contextLabel(s)}</span>
                  </button>
                )
              })}
              {results.isFetching && !results.data && (
                <div className="flex justify-center py-4 text-ds-muted"><Loader2 className="h-4 w-4 animate-spin" /></div>
              )}
              {results.data?.map((r) => {
                const Icon = KIND_ICON[r.kind]
                return (
                  <button key={`${r.kind}-${r.id}`} type="button" className={itemClass} onClick={() => pick(r)}>
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-ds-panel2 text-ds-muted">
                      <Icon className="h-3.5 w-3.5" />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate">{r.title}</span>
                      {r.subtitle && <span className="block truncate text-xs text-ds-muted2">{r.subtitle}</span>}
                    </span>
                  </button>
                )
              })}
              {results.data && results.data.length === 0 && (
                <p className="px-3 py-4 text-center text-xs text-ds-muted2">
                  {debounced ? 'Никого не нашлось среди доступных вам' : 'Начните вводить имя'}
                </p>
              )}
            </div>
          </div>
        )}
      </PopoverContent>
    </Popover>
  )
}
