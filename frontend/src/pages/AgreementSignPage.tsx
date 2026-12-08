import React, { useCallback, useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { CheckCircle2, Download, Eye, FileText, ShieldCheck, X } from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { agreementsApi, Agreement } from '@/api/agreements'
import { downloadBlob } from '@/lib/utils'
import { AuthShell } from '@/components/auth/AuthShell'
import { workspaceHomeFor } from '@/lib/authRouting'
import { useDocumentPreview } from '@/hooks/useDocumentPreview'
import { DocumentViewer } from '@/components/shared/DocumentViewer'
import { QueryError } from '@/components/shared/QueryState'
import { RegulationReader } from '@/components/agreements/RegulationReader'
import { cn } from '@/lib/utils'

/**
 * Подписание регламента. Обязательно для менторов, если у их аудитории есть
 * неподписанный опубликованный регламент (agreement_signature_required) —
 * см. ОС 30/07, Блок C. Экран вне layout, как ChangePasswordPage.
 */
export const AgreementSignPage: React.FC = () => {
  const { user, refreshUser } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()

  // Гейт кладёт в state страницу, с которой человека развернули, — на неё и
  // возвращаем. Без state (зашли на /agreements/sign напрямую) отправляем в
  // рабочее место роли: у ментора это воркспейс, а не CRM.
  const from = (location.state as { from?: string } | null)?.from
  const returnTo = from && from !== '/agreements/sign' ? from : workspaceHomeFor(user?.role)

  // loadError — про загрузку списка, error ниже — про заполнение формы. Имена
  // разные намеренно: это разные беды с разным выходом для человека.
  const { data, isLoading, isError, error: loadError, refetch } = useQuery({
    queryKey: ['agreements', 'pending'],
    queryFn: agreementsApi.pending,
  })

  const pending = (data?.items || []).filter((a) => !a.signed)
  const [index, setIndex] = useState(0)
  const current: Agreement | undefined = pending[index]

  const [fullName, setFullName] = useState(user?.name || '')
  const [checked, setChecked] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [viewed, setViewed] = useState(false)

  const preview = useDocumentPreview(previewOpen ? current ?? null : null)

  useEffect(() => {
    setChecked(false)
    setViewed(false)
    setPreviewOpen(false)
  }, [current?.id])

  // Регламент без файла читается прямо на странице: галочка открывается,
  // когда человек долистал текст до конца (RegulationReader). С файлом —
  // после «Я ознакомился» в превью.
  const markRead = useCallback(() => setViewed(true), [])

  // Пока превью открыто — гасим скролл страницы и вешаем Esc на закрытие.
  useEffect(() => {
    if (!previewOpen) return
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPreviewOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = prevOverflow
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [previewOpen])

  // isError обязателен в условии: при упавшем запросе pending пуст не потому,
  // что подписывать нечего, а потому, что список не пришёл. Без этой проверки
  // человека уводило на returnTo, гейт возвращал его обратно сюда, запрос
  // падал снова — и получался цикл редиректов вместо сообщения об ошибке.
  useEffect(() => {
    if (!isLoading && !isError && pending.length === 0) {
      refreshUser().then(() => navigate(returnTo, { replace: true }))
    }
  }, [isLoading, isError, navigate, pending.length, refreshUser, returnTo])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!current) return
    setError('')
    if (!fullName.trim()) {
      setError('Укажите ФИО')
      return
    }
    if (!checked) {
      setError('Нужно подтвердить согласие')
      return
    }
    setLoading(true)
    try {
      await agreementsApi.sign(current.id, {
        full_name_typed: fullName.trim(),
        checkbox_acknowledged: checked,
      })
      if (index + 1 < pending.length) {
        setIndex(index + 1)
      } else {
        const refreshed = await refetch()
        const remaining = (refreshed.data?.items || []).filter((agreement) => !agreement.signed)
        if (remaining.length === 0) {
          await refreshUser()
          navigate(returnTo, { replace: true })
        }
      }
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } }).response?.data?.detail
      setError(detail || 'Не удалось подписать регламент')
    } finally {
      setLoading(false)
    }
  }

  const handleDownload = async () => {
    if (!current?.file_name) return
    const blob = await agreementsApi.download(current.id)
    downloadBlob(blob, current.file_name)
  }

  const openPreview = () => {
    if (!current) return
    setPreviewOpen(true)
  }

  // Самое дорогое место во всём фронте: страница — жёсткий гейт, и «вечная
  // загрузка» здесь означала бы, что человек потерял доступ к системе целиком,
  // без единой кнопки. Поэтому у ошибки обязана быть кнопка «Повторить».
  if (isError) {
    return (
      <AuthShell eyebrow="Регламент" title="Не удалось проверить" wide hideHomeLink>
        <QueryError error={loadError} onRetry={refetch} colorPrefix="p" />
      </AuthShell>
    )
  }

  if (isLoading || !current) {
    return (
      <AuthShell eyebrow="Регламент" title="Загрузка…" wide hideHomeLink>
        <p className="text-sm text-[#5E5645]">Проверяем регламенты…</p>
      </AuthShell>
    )
  }

  const publishedAt = current.published_at
    ? new Date(current.published_at).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' })
    : null
  const canSign = viewed && checked && Boolean(fullName.trim())

  return (
    <AuthShell
      eyebrow="Регламент"
      title={current.title}
      description={
        current.version > 1
          ? 'Регламент обновлён. Прочитайте новую редакцию и подпишите её, чтобы продолжить работу.'
          : 'Прочитайте и подпишите регламент, чтобы продолжить работу.'
      }
      wide
      hideHomeLink
    >
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
          <span className="rounded-full border border-[#FFD400]/50 bg-[#FFD400]/15 px-3 py-1 font-semibold text-[#29261E]">
            Редакция {current.version}
          </span>
          {publishedAt && (
            <span className="rounded-full border border-[#DED6C5] bg-[#F4F1E8] px-3 py-1 text-[#5E5645]">от {publishedAt}</span>
          )}
          {pending.length > 1 && (
            <span className="flex items-center gap-1.5 rounded-full border border-[#DED6C5] bg-[#F4F1E8] px-3 py-1 text-[#5E5645]">
              Документ {index + 1} из {pending.length}
              <span className="ml-1 flex gap-1" aria-hidden="true">
                {pending.map((a, i) => (
                  <span key={a.id} className={cn('h-1.5 w-1.5 rounded-full', i < index ? 'bg-emerald-500' : i === index ? 'bg-[#FFD400]' : 'bg-[#DED6C5]')} />
                ))}
              </span>
            </span>
          )}
        </div>

        {error && (
          <div role="alert" className="rounded-ctl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-700">
            {error}
          </div>
        )}

        <section className="rounded-card border border-[#DED6C5] bg-[#FFFCF4] p-4 sm:p-5">
          <StepHeader n={1} done={viewed} title="Прочитайте документ">
            {current.file_name
              ? 'Откройте документ, прочитайте его целиком и нажмите «Я ознакомился».'
              : 'Пролистайте текст до конца — полоса сверху покажет, сколько осталось.'}
          </StepHeader>

          {current.body_markdown && (
            <div className="mt-4">
              <RegulationReader markdown={current.body_markdown} onReadToEnd={current.file_name ? () => undefined : markRead} />
            </div>
          )}

          {current.file_name && (
            <div className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-[#DED6C5] bg-[#F4F1E8] p-3">
              <div className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-[#FFD400] text-black">
                <FileText className="h-5 w-5" />
              </div>
              <p className="min-w-0 flex-1 truncate text-sm font-semibold text-[#29261E]">{current.file_name}</p>
              <button
                type="button"
                onClick={openPreview}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-[#FFD400] px-4 text-xs font-black text-black transition hover:bg-[#ffe04d]"
              >
                <Eye className="h-4 w-4" /> {viewed ? 'Открыть ещё раз' : 'Открыть документ'}
              </button>
              <button
                type="button"
                onClick={handleDownload}
                aria-label={`Скачать ${current.file_name}`}
                className="inline-flex h-10 items-center gap-2 rounded-xl border border-[#DED6C5] px-3 text-xs font-bold text-[#5E5645] transition hover:border-[#29261E] hover:text-[#29261E]"
              >
                <Download className="h-4 w-4" /> Скачать
              </button>
            </div>
          )}
        </section>

        <form
          onSubmit={handleSubmit}
          className={cn(
            'space-y-5 rounded-card border p-4 transition-opacity sm:p-5',
            viewed ? 'border-[#DED6C5] bg-[#FFFCF4]' : 'border-[#DED6C5]/60 bg-[#F4F1E8]/60 opacity-60',
          )}
          aria-disabled={!viewed}
        >
          <StepHeader n={2} done={false} title="Подпишите">
            {viewed ? 'Проверьте ФИО и подтвердите согласие.' : 'Станет доступно, когда документ будет прочитан.'}
          </StepHeader>

          <div className="space-y-2">
            <label className="auth-field-label block" htmlFor="full_name">
              ФИО полностью
            </label>
            <input
              id="full_name"
              type="text"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              required
              disabled={!viewed}
              autoComplete="name"
              className="h-12 w-full rounded-ctl border px-4 text-sm transition-colors"
            />
          </div>

          <label
            className={cn(
              'flex cursor-pointer items-start gap-3 rounded-xl border p-4 text-sm leading-6 transition-colors',
              checked ? 'border-emerald-500/50 bg-emerald-500/[0.08] text-[#29261E]' : 'border-[#DED6C5] text-[#29261E]/80 hover:border-[#5E5645]',
              !viewed && 'cursor-not-allowed',
            )}
          >
            <input
              type="checkbox"
              checked={checked}
              disabled={!viewed}
              onChange={(e) => setChecked(e.target.checked)}
              className="mt-1 h-5 w-5 shrink-0 accent-[#FFD400] disabled:opacity-40"
            />
            <span>
              Я прочитал(а) регламент «{current.title}» (редакция {current.version}), согласен(на) с его условиями и
              обязуюсь работать по нему.
            </span>
          </label>

          <button
            type="submit"
            disabled={loading || !canSign}
            className="auth-primary-button h-12 w-full text-[13px] uppercase tracking-[0.14em]"
          >
            {loading ? 'Подписываем…' : index + 1 < pending.length ? 'Подписать и перейти к следующему' : 'Подписать регламент'}
          </button>

          <p className="flex items-start gap-2 text-xs leading-5 text-[#5E5645]">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[#5E5645]" />
            Подпись фиксирует дату и время, ваш IP-адрес и редакцию документа. Если регламент изменят, система попросит
            подписать новую редакцию.
          </p>
        </form>
      </div>

      {previewOpen && createPortal(
        <div className="fixed inset-0 z-[80] flex items-stretch justify-center bg-black/80 p-3 sm:p-6" role="dialog" aria-modal="true" aria-label="Превью документа">
          <div className="flex h-full w-full max-w-5xl flex-col overflow-hidden rounded-card border border-white/15 bg-[#151515] shadow-2xl">
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-white/10 px-4 py-3 sm:px-5">
              <div>
                <p className="text-sm font-bold text-white">Превью документа</p>
                <p className="mt-0.5 text-xs text-white/50">Версия {current.version}</p>
              </div>
              <button type="button" onClick={() => setPreviewOpen(false)} className="grid h-9 w-9 place-items-center rounded-lg text-white/60 hover:bg-white/10 hover:text-white" aria-label="Закрыть превью">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-auto bg-[#242424] p-3 sm:p-5">
              <DocumentViewer preview={preview} title={current.title} />
            </div>
            <div className="flex shrink-0 flex-col gap-3 border-t border-white/10 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-5">
              <p className="text-xs leading-5 text-white/55">После подтверждения превью вы сможете поставить отметку об ознакомлении.</p>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <button
                  type="button"
                  onClick={() => setPreviewOpen(false)}
                  className="inline-flex h-11 items-center justify-center rounded-xl border border-white/15 px-4 text-xs font-bold text-white/70 transition hover:border-white/30 hover:text-white"
                >
                  Закрыть
                </button>
                <button
                  type="button"
                  onClick={() => { setViewed(true); setPreviewOpen(false) }}
                  className="inline-flex h-11 items-center justify-center gap-2 rounded-xl bg-[#FFD400] px-4 text-xs font-black text-black hover:bg-[#ffe04d]"
                >
                  <CheckCircle2 className="h-4 w-4" /> Я ознакомился(ась) с документом
                </button>
              </div>
            </div>
          </div>
        </div>,
        document.body,
      )}
    </AuthShell>
  )
}

const StepHeader: React.FC<{ n: number; done: boolean; title: string; children: React.ReactNode }> = ({ n, done, title, children }) => (
  <div className="flex items-start gap-3">
    <span
      className={cn(
        'grid h-8 w-8 shrink-0 place-items-center rounded-full text-sm font-black',
        done ? 'bg-emerald-400 text-black' : 'bg-[#FFD400] text-black',
      )}
      aria-hidden="true"
    >
      {done ? <CheckCircle2 className="h-4 w-4" /> : n}
    </span>
    <div className="min-w-0">
      <p className="text-sm font-bold text-[#29261E]">
        {title}
        {done && <span className="sr-only"> — выполнено</span>}
      </p>
      <p className="mt-0.5 text-xs leading-5 text-[#5E5645]">{children}</p>
    </div>
  </div>
)
