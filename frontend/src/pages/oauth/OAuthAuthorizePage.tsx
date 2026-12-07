import { useEffect, useMemo, useState } from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { Check, ShieldCheck, X } from 'lucide-react'
import { useAuth } from '@/contexts/AuthContext'
import { AuthShell } from '@/components/auth/AuthShell'
import { OAUTH_RETURN_KEY, mcpApi, readAuthorizeParams, type OAuthAuthorizeInfo } from '@/api/mcp'

function errorText(err: unknown): string {
  const e = err as { response?: { data?: { detail?: string } } }
  return e.response?.data?.detail || 'Не удалось проверить запрос. Попробуйте подключить Claude заново.'
}

/**
 * «Разрешить Claude доступ» — сюда Claude отправляет человека при подключении коннектора (MCP).
 * Вход — обычный вход платформы; после «Разрешить» браузер уходит обратно в Claude с кодом.
 */
export function OAuthAuthorizePage() {
  const { user, isLoading } = useAuth()
  const location = useLocation()
  const params = useMemo(() => readAuthorizeParams(location.search), [location.search])
  const [info, setInfo] = useState<OAuthAuthorizeInfo | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!user) return
    mcpApi.info(params).then(setInfo).catch((err) => setError(errorText(err)))
  }, [user, params])

  if (isLoading) return <p className="p-8 text-center text-sm opacity-70">Загрузка…</p>
  if (!user) {
    sessionStorage.setItem(OAUTH_RETURN_KEY, location.pathname + location.search)
    return <Navigate to="/login" replace />
  }

  const finish = async (approve: boolean) => {
    setBusy(true)
    setError('')
    try {
      const res = approve ? await mcpApi.approve(params) : await mcpApi.deny(params)
      window.location.assign(res.redirect_to)
    } catch (err) {
      setError(errorText(err))
      setBusy(false)
    }
  }

  return (
    <AuthShell eyebrow="Подключение" title="Доступ для Claude" hideHomeLink>
      {error && <p role="alert" className="rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-sm text-red-300">{error}</p>}
      {!info && !error && <p className="text-sm opacity-70">Проверяем запрос…</p>}
      {info && (
        <div className="space-y-4 text-sm">
          <p>
            <b>{info.client_name}</b> просит доступ к платформе TeenTechEd от имени <b>{info.user_name}</b>.
            Ответ уйдёт на <span className="font-mono">{info.redirect_host}</span>.
          </p>
          <ul className="space-y-2">
            <li className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-yellow-400" />Читать то, что видите вы: учеников, задачи, встречи, финансы, подсчёты — с вашими правами.</li>
            {info.can_edit ? (
              <li className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-yellow-400" />Вносить изменения — только после того, как вы подтвердите каждое в чате с Claude.</li>
            ) : (
              <li className="flex gap-2"><X className="mt-0.5 h-4 w-4 shrink-0 text-yellow-400" />Изменять данные не сможет.</li>
            )}
            <li className="flex gap-2"><ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-yellow-400" />Отключить можно в любой момент: «Профиль» → «Claude».</li>
          </ul>
          <p className="opacity-70">Данные учеников будут переданы в Claude (Anthropic) без замены имён.</p>
          {!info.allowed && (
            <p className="rounded-lg border border-yellow-400/40 bg-yellow-400/10 p-3">
              Вашей роли подключать Claude не разрешено. Попросите администратора выдать право в «Права доступа».
            </p>
          )}
          <div className="flex gap-2">
            <button type="button" disabled={busy || !info.allowed} onClick={() => finish(true)}
              className="flex-1 rounded-lg bg-yellow-400 px-4 py-2.5 font-bold text-black transition hover:bg-yellow-300 disabled:opacity-40">
              Разрешить
            </button>
            <button type="button" disabled={busy} onClick={() => finish(false)}
              className="flex-1 rounded-lg border border-current/30 px-4 py-2.5 font-semibold transition hover:bg-white/5 disabled:opacity-40">
              Отказать
            </button>
          </div>
        </div>
      )}
    </AuthShell>
  )
}
