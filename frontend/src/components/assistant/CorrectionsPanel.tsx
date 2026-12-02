import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, X } from 'lucide-react'
import { assistantApi, assistantKeys, type AssistantMemoryItem } from '@/api/assistant'
import { toast } from '@/hooks/use-toast'
import { cn } from '@/lib/utils'

type Tab = 'proposed' | 'approved'

/** Очередь поправок «как правильно» (👎 под ответом). Принятая поправка становится памятью ассистента.
 * Панель рендерится внутри страницы (не в портале), чтобы работали цвета темы оболочки. */
export function CorrectionsPanel({ onClose }: { onClose: () => void }) {
  const [tab, setTab] = useState<Tab>('proposed')
  const list = useQuery({ queryKey: assistantKeys.memory(tab), queryFn: () => assistantApi.memory(tab) })
  const items = list.data?.items ?? []

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/40" onClick={onClose}>
      <aside
        role="dialog"
        aria-label="Поправки ассистента"
        className="flex h-full w-full max-w-[560px] flex-col border-l border-ds-line bg-ds-bg shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-center gap-2 border-b border-ds-line px-4 py-3">
          <div className="min-w-0 flex-1">
            <div className="text-base font-semibold text-ds-ink">Поправки ассистента</div>
            <div className="text-xs text-ds-muted">
              Из 👎 «как правильно». Принятые ассистент учитывает в следующих ответах.
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть"
            className="flex h-9 w-9 items-center justify-center rounded-lg text-ds-muted hover:bg-ds-panel2 hover:text-ds-ink"
          >
            <X className="h-[18px] w-[18px]" />
          </button>
        </header>
        <div className="flex gap-1 px-4 pt-3">
          {(['proposed', 'approved'] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              className={cn(
                'rounded-lg px-3 py-1.5 text-sm',
                tab === t ? 'bg-ds-panel2 font-medium text-ds-ink' : 'text-ds-muted hover:text-ds-ink',
              )}
            >
              {t === 'proposed' ? 'Ждут проверки' : 'Принятые'}
            </button>
          ))}
        </div>
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
          {list.isLoading && <p className="text-sm text-ds-muted">Загружаю…</p>}
          {list.isError && <p className="text-sm text-red-500">Не удалось загрузить поправки.</p>}
          {!list.isLoading && !items.length && (
            <p className="text-sm text-ds-muted">
              {tab === 'proposed' ? 'Новых поправок нет.' : 'Принятых поправок пока нет.'}
            </p>
          )}
          {items.map((m) => (
            <CorrectionCard key={m.id} item={m} editable={tab === 'proposed'} />
          ))}
        </div>
      </aside>
    </div>
  )
}

function CorrectionCard({ item, editable }: { item: AssistantMemoryItem; editable: boolean }) {
  const qc = useQueryClient()
  const [text, setText] = useState(item.text)
  const [scope, setScope] = useState<'global' | 'user'>(item.scope)
  const review = useMutation({
    mutationFn: (approve: boolean) => assistantApi.reviewMemory(item.id, { approve, text, scope }),
    onSuccess: (_, approve) => {
      qc.invalidateQueries({ queryKey: ['assistant', 'memory'] })
      toast({ title: approve ? 'Поправка принята — ассистент будет её учитывать' : 'Поправка отклонена' })
    },
    onError: () => toast({ title: 'Не удалось сохранить', variant: 'destructive' }),
  })
  return (
    <article className="rounded-xl border border-ds-line bg-ds-panel p-3 text-sm">
      {item.question && (
        <p className="text-ds-ink">
          <span className="text-ds-muted">Вопрос: </span>
          {item.question}
        </p>
      )}
      {item.answer && (
        <details className="mt-1">
          <summary className="cursor-pointer text-xs text-ds-muted">Ответ ассистента</summary>
          <p className="mt-1 whitespace-pre-line text-xs text-ds-muted">{item.answer}</p>
        </details>
      )}
      {editable ? (
        <>
          <label htmlFor={`mem-${item.id}`} className="mt-2 block text-xs font-medium text-ds-muted">
            Как правильно (можно поправить формулировку)
          </label>
          <textarea
            id={`mem-${item.id}`}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            className="mt-1 w-full resize-y rounded-lg border border-ds-line bg-ds-bg px-3 py-2 text-sm text-ds-ink outline-none focus:border-ds-accent"
          />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <select
              value={scope}
              onChange={(e) => setScope(e.target.value as 'global' | 'user')}
              aria-label="Для кого поправка"
              className="rounded-lg border border-ds-line bg-ds-bg px-2 py-1.5 text-xs text-ds-ink"
            >
              <option value="global">Для всех</option>
              <option value="user">Только для автора</option>
            </select>
            <div className="flex-1" />
            <button
              type="button"
              disabled={review.isPending}
              onClick={() => review.mutate(false)}
              className="rounded-lg px-3 py-1.5 text-sm text-ds-muted hover:text-ds-ink disabled:opacity-50"
            >
              Отклонить
            </button>
            <button
              type="button"
              disabled={review.isPending || text.trim().length < 3}
              onClick={() => review.mutate(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-ds-accent px-3 py-1.5 text-sm font-medium text-black disabled:opacity-50"
            >
              <Check className="h-4 w-4" />
              Принять
            </button>
          </div>
        </>
      ) : (
        <p className="mt-2 text-ds-ink">
          <span className="text-ds-muted">Поправка: </span>
          {item.text}
          <span className="ml-1 text-xs text-ds-muted2">· {item.scope === 'global' ? 'для всех' : 'для автора'}</span>
        </p>
      )}
    </article>
  )
}
