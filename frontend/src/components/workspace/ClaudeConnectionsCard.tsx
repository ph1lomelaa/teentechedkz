import { useCallback, useEffect, useState } from 'react'
import { Bot, Copy } from 'lucide-react'
import { mcpApi, type ClaudeConnections } from '@/api/mcp'

function when(value: string | null): string {
  return value ? new Date(value).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' }) : '—'
}

/** Подключения Claude (MCP) в профиле: адрес коннектора и кнопка «Отключить». Скрыта, пока MCP выключен. */
export function ClaudeConnectionsCard() {
  const [data, setData] = useState<ClaudeConnections | null>(null)
  const [copied, setCopied] = useState(false)
  const load = useCallback(() => { mcpApi.connections().then(setData).catch(() => setData(null)) }, [])
  useEffect(load, [load])

  if (!data || !data.enabled || (!data.allowed && data.connections.length === 0)) return null

  return (
    <section className="rounded-panel border border-w-line bg-w-panel p-4">
      <h2 className="flex items-center gap-2 text-sm font-bold text-w-ink"><Bot className="h-4 w-4" /> Claude</h2>
      <p className="mt-1 text-sm text-w-muted">
        Claude может читать платформу с вашими правами. В claude.ai: «Настройки» → «Коннекторы» → «Добавить свой» → этот адрес.
      </p>
      <div className="mt-3 flex items-center gap-2">
        <code className="min-w-0 flex-1 truncate rounded-ctl border border-w-line px-2 py-1.5 text-xs text-w-ink">{data.url}</code>
        <button type="button" onClick={() => { void navigator.clipboard?.writeText(data.url); setCopied(true) }}
          className="inline-flex items-center gap-1 rounded-ctl border border-w-line px-2 py-1.5 text-xs font-semibold text-w-ink hover:border-w-accentDim">
          <Copy className="h-3.5 w-3.5" />{copied ? 'Скопировано' : 'Копировать'}
        </button>
      </div>
      {data.connections.length === 0 ? (
        <p className="mt-3 text-sm text-w-muted">Подключений нет.</p>
      ) : (
        <ul className="mt-3 divide-y divide-w-line">
          {data.connections.map((c) => (
            <li key={c.id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <div>
                <div className="font-semibold text-w-ink">{c.client_name}</div>
                <div className="text-xs text-w-muted">подключён {when(c.created_at)} · последний запрос {when(c.last_used_at)}</div>
              </div>
              <button type="button" onClick={() => mcpApi.disconnect(c.id).then(load)}
                className="rounded-ctl border border-w-line px-3 py-1.5 text-xs font-semibold text-w-ink hover:border-red-400 hover:text-red-400">
                Отключить
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
