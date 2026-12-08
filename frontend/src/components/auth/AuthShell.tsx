import type React from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'

interface AuthShellProps {
  eyebrow: string
  title: string
  description?: React.ReactNode
  children: React.ReactNode
  wide?: boolean
  /** Экраны-«ворота» (подпись регламента) уйти на главную не дают — там ссылка лишняя. */
  hideHomeLink?: boolean
  /** @deprecated Весь редизайн — только светлая тема (решение владельца 09.12.2026):
   * AuthShell теперь всегда светлый. Проп оставлен, чтобы не трогать вызовы. */
  light?: boolean
}

// Публичные экраны входа/регистрации/приглашения — светлая тема (кадр 03 «Вход»,
// узел 127:117): кремовый фон, белая карточка, малые радиусы, чёрная основная
// кнопка. Цвета — из узла 321:712 (bg/page #FBF8EF, bg/surface #FFFCF4,
// border/default #DED6C5, text/primary #29261E, text/secondary #5E5645).
export function AuthShell({ eyebrow, title, description, children, wide = false, hideHomeLink = false }: AuthShellProps) {
  return (
    <main className="auth-shell relative min-h-[100dvh] overflow-x-hidden bg-[#FBF8EF] text-[#29261E]">
      {!hideHomeLink && (
        <Link
          to="/"
          className="absolute left-6 top-6 z-10 flex items-center gap-1.5 rounded-pill bg-[#F4DD8C] px-3 py-1.5 text-xs font-semibold text-[#29261E] transition hover:bg-[#F9EDBA] sm:left-8 sm:top-8"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          На главную
        </Link>
      )}

      <div className="flex min-h-[100dvh] items-center justify-center px-4 py-16 sm:px-6 sm:py-20">
        <div className={`w-full ${wide ? 'max-w-3xl' : 'max-w-[440px]'}`}>
          <div className="rounded-card border border-[#DED6C5] bg-[#FFFCF4] p-5 sm:p-8">
            <div className="mb-6">
              <p className="text-[13px] uppercase tracking-wide text-[#5E5645]">{eyebrow}</p>
              <h1 className="mt-1 font-display text-2xl font-extrabold tracking-tight text-[#29261E]">{title}</h1>
              {description && <div className="mt-2 text-sm leading-6 text-[#5E5645]">{description}</div>}
            </div>
            {children}
          </div>
        </div>
      </div>
    </main>
  )
}
