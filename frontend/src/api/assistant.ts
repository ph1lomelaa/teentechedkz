import apiClient, { API_BASE, getAccessToken, refreshAccessToken } from './client'

export interface AssistantStatus {
  enabled: boolean
  can_export: boolean
  telegram_content: boolean
  actions_enabled: boolean
  /** Может разбирать поправки «как правильно» (админ, академ-хед). */
  can_review?: boolean
  tools: string[]
  examples: string[]
}

export interface AssistantThread {
  id: string
  title: string
  channel: string
  created_at: string | null
  updated_at: string | null
}

/** Один вызов инструмента под ответом — для блока «Как посчитано». */
export interface AssistantSource {
  id: string
  tool: string
  label: string
  args: Record<string, unknown>
  /** По этому шагу можно выгрузить Excel (SQL в браузер не передаётся). */
  exportable: boolean
  /** «Как посчитано» простыми словами. */
  explain?: string | null
  total_rows: number | null
  shown_rows: number | null
  truncated: boolean
  error: string | null
  note: string | null
}

/** Файл или фото, приложенные к вопросу. Скачать может только автор. */
export interface AssistantAttachment {
  id: string
  kind: 'image' | 'document'
  file_name: string
  mime_type: string
  size: number
  has_text: boolean
}

/** Объект платформы, прикреплённый к вопросу: ученик, сотрудник, открытая страница, выделенный текст. */
export interface AssistantContextItem {
  kind: 'student' | 'staff' | 'page' | 'selection'
  id?: string
  title: string
  subtitle?: string
  path?: string
  text?: string
}

export interface AssistantMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  created_at: string | null
  sources?: AssistantSource[]
  attachments?: AssistantAttachment[]
  context?: AssistantContextItem[]
  truncated?: boolean
  /** Ответ — текст ошибки (модель недоступна и т.п.). */
  error?: boolean
  feedback?: { good: boolean; comment?: string | null } | null
  /** small — дешёвая модель, full — старшая; cascade — переотвечено старшей. */
  mode?: 'small' | 'full'
  topic?: string
  cascade?: boolean
}

export interface AssistantJob {
  id: string
  kind: string
  status: 'queued' | 'running' | 'done' | 'failed'
  done: number
  total: number
  result: string | null
  error: string | null
  created_at: string | null
}

export interface AssistantThreadDetail extends AssistantThread {
  messages: AssistantMessage[]
  jobs: AssistantJob[]
}

export type AssistantEvent =
  | { type: 'tool'; name: string; text: string }
  | { type: 'tool_done'; name: string; message_id: string; total_rows: number | null; truncated: boolean; error: string | null }
  | { type: 'delta'; text: string }
  /** Таблица/число, которые построил сервер (уже с настоящими именами). */
  | { type: 'display'; markdown: string }
  /** Служебный статус, например «Уточняю ответ…» при каскаде на старшую модель. */
  | { type: 'status'; text: string }
  | { type: 'progress'; done: number; total: number; text: string }
  | { type: 'job'; job_id: string; total: number; text: string }
  | { type: 'export'; export_id: string; file_name: string; rows: number }
  | {
      type: 'done'
      message_id: string
      truncated: boolean
      content: string
      thread_title: string
      mode?: 'small' | 'full'
      cascade?: boolean
    }
  | { type: 'error'; text: string }

const data = <T>(p: Promise<{ data: T }>) => p.then((r) => r.data)

/** Поправка «как правильно» из 👎: после подтверждения становится памятью ассистента. */
export interface AssistantMemoryItem {
  id: string
  text: string
  question: string | null
  answer: string
  status: 'proposed' | 'approved' | 'rejected'
  scope: 'global' | 'user'
  created_at: string | null
  reviewed_at: string | null
  people: number
}

export const assistantKeys = {
  status: ['assistant', 'status'] as const,
  memory: (status: string) => ['assistant', 'memory', status] as const,
  threads: ['assistant', 'threads'] as const,
  thread: (id: string) => ['assistant', 'thread', id] as const,
  job: (id: string) => ['assistant', 'job', id] as const,
}

export const assistantApi = {
  status: () => data<AssistantStatus>(apiClient.get('/assistant/status')),
  threads: () => data<AssistantThread[]>(apiClient.get('/assistant/threads')),
  createThread: () => data<AssistantThread>(apiClient.post('/assistant/threads')),
  thread: (id: string) => data<AssistantThreadDetail>(apiClient.get(`/assistant/threads/${id}`)),
  deleteThread: (id: string) => data<{ ok: boolean }>(apiClient.delete(`/assistant/threads/${id}`)),
  job: (id: string) => data<AssistantJob>(apiClient.get(`/assistant/jobs/${id}`)),
  uploadAttachment: (file: File, onProgress?: (percent: number) => void, signal?: AbortSignal) => {
    const form = new FormData()
    form.append('file', file)
    return data<AssistantAttachment>(
      apiClient.post('/assistant/attachments', form, {
        signal,
        // Клиент по умолчанию шлёт JSON; для файла нужен multipart (границу axios добавит сам).
        headers: { 'Content-Type': 'multipart/form-data' },
        onUploadProgress: (e) => {
          if (onProgress && e.total) onProgress(Math.round((e.loaded / e.total) * 100))
        },
      }),
    )
  },
  /** Файл вложения как Blob — через авторизованный запрос (для превью и галереи). */
  attachmentBlob: (id: string) =>
    apiClient.get(`/assistant/attachments/${id}`, { responseType: 'blob' }).then((r) => r.data as Blob),
  contextSearch: (q: string) =>
    data<AssistantContextItem[]>(apiClient.get('/assistant/context/search', { params: { q } })),
  contextStudent: (id: string) => data<AssistantContextItem>(apiClient.get(`/assistant/context/students/${id}`)),
  feedback: (messageId: string, good: boolean, comment?: string) =>
    data<{ ok: boolean; candidate: boolean; correction?: boolean }>(
      apiClient.post(`/assistant/messages/${messageId}/feedback`, { good, comment }),
    ),
  memory: (status: 'proposed' | 'approved' | 'rejected' = 'proposed') =>
    data<{ items: AssistantMemoryItem[] }>(apiClient.get('/assistant/memory', { params: { status } })),
  reviewMemory: (id: string, body: { approve: boolean; text?: string; scope?: 'global' | 'user' }) =>
    data<AssistantMemoryItem>(apiClient.post(`/assistant/memory/${id}/review`, body)),
  createExport: (toolMessageId: string, format: 'xlsx' | 'csv' = 'xlsx') =>
    data<{ id: string; file_name: string; rows: number; note: string | null }>(
      apiClient.post('/assistant/exports', { tool_message_id: toolMessageId, format }),
    ),
  /** Скачать файл выгрузки: только через авторизованный запрос, без публичных ссылок. */
  downloadExport: async (exportId: string, fileName: string) => {
    const response = await apiClient.get(`/assistant/exports/${exportId}`, { responseType: 'blob' })
    const url = URL.createObjectURL(response.data as Blob)
    const a = document.createElement('a')
    a.href = url
    a.download = fileName
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
}

/** Разобрать накопленный SSE-текст: события и необработанный хвост. */
export function parseSse(buffer: string): { events: AssistantEvent[]; rest: string } {
  const events: AssistantEvent[] = []
  const parts = buffer.split('\n\n')
  const rest = parts.pop() ?? ''
  for (const part of parts) {
    const line = part.split('\n').find((l) => l.startsWith('data: '))
    if (!line) continue
    try {
      events.push(JSON.parse(line.slice(6)) as AssistantEvent)
    } catch {
      // битый кусок пропускаем — поток продолжится
    }
  }
  return { events, rest }
}

export class AssistantHttpError extends Error {
  constructor(public status: number, message: string) {
    super(message)
  }
}

/** Задать вопрос: ответ приходит потоком событий (SSE) через fetch — axios не умеет стрим. */
export async function askAssistant(
  threadId: string,
  text: string,
  onEvent: (event: AssistantEvent) => void,
  signal?: AbortSignal,
  attachmentIds: string[] = [],
  context: AssistantContextItem[] = [],
): Promise<void> {
  const send = (token: string | null) =>
    fetch(`${API_BASE}/api/v1/assistant/threads/${threadId}/messages`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      credentials: 'include',
      body: JSON.stringify({
        text,
        attachment_ids: attachmentIds,
        context: context.map(({ kind, id, title, path, text: selected }) => ({ kind, id, title, path, text: selected })),
      }),
      signal,
    })
  let response = await send(getAccessToken())
  if (response.status === 401) {
    const fresh = await refreshAccessToken()
    response = await send(fresh)
  }
  if (!response.ok || !response.body) {
    let detail = 'Не удалось отправить вопрос'
    try {
      const body = await response.json()
      if (typeof body?.detail === 'string') detail = body.detail
    } catch {
      // ответ без JSON
    }
    throw new AssistantHttpError(response.status, detail)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const { events, rest } = parseSse(buffer)
    buffer = rest
    events.forEach(onEvent)
  }
  const { events } = parseSse(buffer + '\n\n')
  events.forEach(onEvent)
}
