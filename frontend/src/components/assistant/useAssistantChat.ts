import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AssistantHttpError,
  askAssistant,
  assistantApi,
  assistantKeys,
  type AssistantAttachment,
  type AssistantContextItem,
  type AssistantEvent,
  type AssistantMessage,
} from '@/api/assistant'
import { toast } from '@/hooks/use-toast'
import type { ComposerHandle } from './Composer'
import { useUploads } from './Composer'

export interface LiveAnswer {
  text: string
  status: string | null
  progress: { done: number; total: number } | null
  displays: string[]
}

export interface Pending {
  text: string
  attachments: AssistantAttachment[]
  context: AssistantContextItem[]
}

/** Состояние одного чата с ассистентом: диалог, ввод, вложения, контекст, стрим ответа. */
export function useAssistantChat(initialThreadId: string | null = null, allowed = true) {
  const qc = useQueryClient()
  const [threadId, setThreadId] = useState<string | null>(initialThreadId)
  const [input, setInput] = useState('')
  const [context, setContext] = useState<AssistantContextItem[]>([])
  const [pending, setPending] = useState<Pending | null>(null)
  const [live, setLive] = useState<LiveAnswer | null>(null)
  const uploads = useUploads()
  const abortRef = useRef<AbortController | null>(null)
  const composerRef = useRef<ComposerHandle | null>(null)

  const status = useQuery({ queryKey: assistantKeys.status, queryFn: assistantApi.status, enabled: allowed, staleTime: 60_000 })
  const threads = useQuery({ queryKey: assistantKeys.threads, queryFn: assistantApi.threads, enabled: !!status.data?.enabled })
  const thread = useQuery({
    queryKey: assistantKeys.thread(threadId ?? ''),
    queryFn: () => assistantApi.thread(threadId!),
    enabled: !!threadId && !!status.data?.enabled,
  })

  useEffect(() => () => abortRef.current?.abort(), [])

  const messages: AssistantMessage[] = useMemo(() => thread.data?.messages ?? [], [thread.data])
  const jobs = thread.data?.jobs ?? []
  const busy = pending !== null

  const createThread = useMutation({
    mutationFn: assistantApi.createThread,
    onSuccess: () => qc.invalidateQueries({ queryKey: assistantKeys.threads }),
  })

  const newChat = useCallback(() => {
    if (busy) return
    setThreadId(null)
    setInput('')
    setContext([])
    uploads.clear()
    setTimeout(() => composerRef.current?.focus(), 0)
  }, [busy, uploads])

  /** extraContext — контекст, который добавляется к явно прикреплённому (например, «эта страница»). */
  const send = async (raw?: string, extraContext: AssistantContextItem[] = []) => {
    const question = (raw ?? input).trim()
    if (!question || busy || uploads.uploading) return
    const files = uploads.ready
    const items = [...context, ...extraContext].slice(0, 6)
    let id = threadId
    if (!id) {
      try {
        id = (await createThread.mutateAsync()).id
        setThreadId(id)
      } catch {
        toast({ title: 'Не удалось начать диалог', variant: 'destructive' })
        return
      }
    }
    setInput('')
    setContext([])
    uploads.clear()
    setPending({ text: question, attachments: files, context: items })
    // Пока ответ готовится — только точки, без «Думаю…» и названий шагов (просьба команды 04.12.2026).
    setLive({ text: '', status: null, progress: null, displays: [] })
    const controller = new AbortController()
    abortRef.current = controller
    let titled = false
    try {
      await askAssistant(
        id,
        question,
        (event: AssistantEvent) => {
          // Сервер уже назвал диалог по вопросу — обновить список и шапку, не дожидаясь ответа.
          if (!titled) {
            titled = true
            qc.invalidateQueries({ queryKey: assistantKeys.threads })
          }
          setLive((prev) => {
            const cur = prev ?? { text: '', status: null, progress: null, displays: [] }
            switch (event.type) {
              case 'delta':
                return { ...cur, text: cur.text + event.text, status: null }
              case 'tool':
                return cur
              case 'display':
                return { ...cur, displays: [...cur.displays, event.markdown] }
              case 'status':
                return cur
              case 'progress':
                // Длинные сводки (Telegram) — только полоска прогресса, без текста.
                return { ...cur, progress: { done: event.done, total: event.total } }
              case 'job':
                return { ...cur, status: event.text }
              case 'export':
                void assistantApi.downloadExport(event.export_id, event.file_name)
                return cur
              case 'error':
                return { ...cur, status: null }
              default:
                return cur
            }
          })
        },
        controller.signal,
        files.map((f) => f.id),
        items,
      )
    } catch (e) {
      if (!(e instanceof DOMException && e.name === 'AbortError')) {
        const message = e instanceof AssistantHttpError ? e.message : 'Связь прервалась. Попробуйте ещё раз.'
        toast({ title: message, variant: 'destructive' })
      }
    } finally {
      await qc.invalidateQueries({ queryKey: assistantKeys.thread(id) })
      qc.invalidateQueries({ queryKey: assistantKeys.threads })
      setPending(null)
      setLive(null)
      composerRef.current?.focus()
    }
  }

  const addContext = useCallback((items: AssistantContextItem[]) => {
    setContext((prev) => {
      const key = (c: AssistantContextItem) => `${c.kind}:${c.id ?? c.path ?? c.text?.slice(0, 80)}`
      const seen = new Set(prev.map(key))
      return [...prev, ...items.filter((c) => !seen.has(key(c)))].slice(0, 6)
    })
  }, [])

  return {
    status,
    threads,
    thread,
    threadId,
    setThreadId,
    input,
    setInput,
    context,
    setContext,
    addContext,
    uploads,
    pending,
    live,
    busy,
    messages,
    jobs,
    send,
    newChat,
    stop: () => abortRef.current?.abort(),
    composerRef,
  }
}

export type AssistantChat = ReturnType<typeof useAssistantChat>
