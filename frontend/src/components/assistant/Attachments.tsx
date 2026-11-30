import { useCallback, useEffect, useState } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { ChevronLeft, ChevronRight, Download, FileSpreadsheet, FileText, ImageOff, Loader2, X } from 'lucide-react'
import { assistantApi, type AssistantAttachment } from '@/api/assistant'
import { cn } from '@/lib/utils'

/** Object URL файла вложения. Скачивается через авторизованный запрос один раз за сессию. */
const urlCache = new Map<string, Promise<string>>()

export function attachmentUrl(id: string): Promise<string> {
  let p = urlCache.get(id)
  if (!p) {
    p = assistantApi.attachmentBlob(id).then((blob) => URL.createObjectURL(blob))
    p.catch(() => urlCache.delete(id))
    urlCache.set(id, p)
  }
  return p
}

export function useAttachmentUrl(id: string | null): { url: string | null; failed: boolean } {
  const [state, setState] = useState<{ url: string | null; failed: boolean }>({ url: null, failed: false })
  useEffect(() => {
    if (!id) return
    let alive = true
    attachmentUrl(id).then(
      (url) => alive && setState({ url, failed: false }),
      () => alive && setState({ url: null, failed: true }),
    )
    return () => {
      alive = false
    }
  }, [id])
  return state
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} КБ`
  return `${(bytes / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`
}

export function FileIcon({ name, className }: { name: string; className?: string }) {
  const low = name.toLowerCase()
  const sheet = low.endsWith('.xlsx') || low.endsWith('.csv')
  const Icon = sheet ? FileSpreadsheet : FileText
  const ext = low.includes('.') ? low.split('.').pop()!.toUpperCase().slice(0, 4) : 'FILE'
  return (
    <div
      className={cn(
        'relative flex h-10 w-10 shrink-0 items-center justify-center rounded-xl',
        sheet ? 'bg-ds-good/15 text-ds-good' : low.endsWith('.pdf') ? 'bg-ds-danger/15 text-ds-danger' : 'bg-ds-accent/15 text-ds-accentText',
        className,
      )}
    >
      <Icon className="h-5 w-5" />
      <span className="absolute -bottom-1 rounded bg-ds-panel px-1 text-[8px] font-bold leading-3 text-ds-muted ring-1 ring-ds-line">
        {ext}
      </span>
    </div>
  )
}

function Thumb({ att, onOpen, className, overlay }: {
  att: AssistantAttachment
  onOpen: () => void
  className?: string
  overlay?: string
}) {
  const { url, failed } = useAttachmentUrl(att.id)
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`Открыть ${att.file_name}`}
      className={cn(
        'group relative overflow-hidden rounded-2xl bg-ds-panel2 ring-1 ring-ds-line transition hover:ring-ds-accent/60',
        className,
      )}
    >
      {url ? (
        <img src={url} alt={att.file_name} className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.03]" />
      ) : (
        <div className="flex h-full w-full items-center justify-center text-ds-muted2">
          {failed ? <ImageOff className="h-5 w-5" /> : <Loader2 className="h-5 w-5 animate-spin" />}
        </div>
      )}
      {overlay && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/55 text-xl font-semibold text-white">
          {overlay}
        </div>
      )}
    </button>
  )
}

async function download(att: AssistantAttachment) {
  const url = await attachmentUrl(att.id)
  const a = document.createElement('a')
  a.href = url
  a.download = att.file_name
  document.body.appendChild(a)
  a.click()
  a.remove()
}

export function FileCard({ att }: { att: AssistantAttachment }) {
  return (
    <button
      type="button"
      onClick={() => void download(att)}
      className="flex w-64 max-w-full items-center gap-3 rounded-2xl border border-ds-line bg-ds-panel px-3 py-2.5 text-left transition hover:border-ds-accent/50"
    >
      <FileIcon name={att.file_name} />
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium text-ds-ink">{att.file_name}</div>
        <div className="text-xs text-ds-muted">{formatSize(att.size)}{att.has_text ? '' : ' · без текста'}</div>
      </div>
      <Download className="h-4 w-4 shrink-0 text-ds-muted2" />
    </button>
  )
}

const MAX_TILES = 6

/** Вложения сообщения: фото — галереей с просмотром во весь экран, документы — карточками. */
export function AttachmentGallery({ attachments, align = 'end' }: {
  attachments: AssistantAttachment[]
  align?: 'start' | 'end'
}) {
  const images = attachments.filter((a) => a.kind === 'image')
  const docs = attachments.filter((a) => a.kind !== 'image')
  const [open, setOpen] = useState<number | null>(null)
  if (!attachments.length) return null
  const shown = images.slice(0, MAX_TILES)
  const single = images.length === 1
  return (
    <div className={cn('flex flex-col gap-2', align === 'end' ? 'items-end' : 'items-start')}>
      {images.length > 0 && (
        <div
          className={cn(
            'grid gap-1.5',
            single ? 'grid-cols-1' : images.length === 2 || images.length === 4 ? 'grid-cols-2' : 'grid-cols-3',
          )}
        >
          {shown.map((att, i) => (
            <Thumb
              key={att.id}
              att={att}
              onOpen={() => setOpen(i)}
              className={single ? 'h-64 w-72 max-w-full' : 'h-28 w-28 sm:h-32 sm:w-32'}
              overlay={i === MAX_TILES - 1 && images.length > MAX_TILES ? `+${images.length - MAX_TILES + 1}` : undefined}
            />
          ))}
        </div>
      )}
      {docs.length > 0 && (
        <div className={cn('flex flex-wrap gap-2', align === 'end' ? 'justify-end' : 'justify-start')}>
          {docs.map((att) => <FileCard key={att.id} att={att} />)}
        </div>
      )}
      <Lightbox images={images} index={open} onIndex={setOpen} />
    </div>
  )
}

/** Просмотр фото во весь экран: стрелки, клавиши ←/→, Esc, скачивание. */
export function Lightbox({ images, index, onIndex }: {
  images: AssistantAttachment[]
  index: number | null
  onIndex: (i: number | null) => void
}) {
  const current = index !== null ? images[index] : null
  const { url } = useAttachmentUrl(current?.id ?? null)
  const go = useCallback(
    (delta: number) => {
      if (index === null || !images.length) return
      onIndex((index + delta + images.length) % images.length)
    },
    [index, images.length, onIndex],
  )
  useEffect(() => {
    if (index === null) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'ArrowRight') go(1)
      if (e.key === 'ArrowLeft') go(-1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [index, go])

  return (
    <Dialog.Root open={index !== null} onOpenChange={(o) => !o && onIndex(null)}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/90 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content className="fixed inset-0 z-50 flex flex-col outline-none" aria-describedby={undefined}>
          <div className="flex items-center gap-3 px-4 py-3 text-white">
            <Dialog.Title className="min-w-0 flex-1 truncate text-sm font-medium">
              {current?.file_name}
              {images.length > 1 && index !== null && (
                <span className="ml-2 text-white/50">{index + 1} / {images.length}</span>
              )}
            </Dialog.Title>
            {current && (
              <button
                type="button"
                onClick={() => void download(current)}
                className="rounded-full p-2 text-white/80 hover:bg-white/10 hover:text-white"
                aria-label="Скачать"
              >
                <Download className="h-5 w-5" />
              </button>
            )}
            <Dialog.Close className="rounded-full p-2 text-white/80 hover:bg-white/10 hover:text-white" aria-label="Закрыть">
              <X className="h-5 w-5" />
            </Dialog.Close>
          </div>
          <div className="relative flex min-h-0 flex-1 items-center justify-center px-4 pb-6" onClick={() => onIndex(null)}>
            {url ? (
              <img
                src={url}
                alt={current?.file_name}
                onClick={(e) => e.stopPropagation()}
                className="max-h-full max-w-full rounded-xl object-contain shadow-2xl"
              />
            ) : (
              <Loader2 className="h-8 w-8 animate-spin text-white/60" />
            )}
            {images.length > 1 && (
              <>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); go(-1) }}
                  className="absolute left-4 top-1/2 -translate-y-1/2 rounded-full bg-white/10 p-3 text-white hover:bg-white/20"
                  aria-label="Предыдущее фото"
                >
                  <ChevronLeft className="h-6 w-6" />
                </button>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); go(1) }}
                  className="absolute right-4 top-1/2 -translate-y-1/2 rounded-full bg-white/10 p-3 text-white hover:bg-white/20"
                  aria-label="Следующее фото"
                >
                  <ChevronRight className="h-6 w-6" />
                </button>
              </>
            )}
          </div>
          {images.length > 1 && (
            <div className="flex justify-center gap-2 overflow-x-auto px-4 pb-4">
              {images.map((img, i) => (
                <Thumb
                  key={img.id}
                  att={img}
                  onOpen={() => onIndex(i)}
                  className={cn('h-14 w-14 shrink-0 rounded-xl', i === index ? 'ring-2 ring-ds-accent' : 'opacity-60')}
                />
              ))}
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
