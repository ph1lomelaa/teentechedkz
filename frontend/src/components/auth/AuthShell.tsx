import type React from 'react'
import { Link } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { BeeMark } from '@/pages/LandingPage'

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
      {/* Мобильная шапка (кадр «Моб · Вход» 325:176) — логотип слева, «Закрыть» справа,
          без плавающей плашки и без карточки с рамкой: на телефоне контент идёт вровень
          с экраном, а не уменьшенной копией десктопа. */}
      <div className="flex items-center justify-between px-4 py-4 sm:hidden">
        <Link to="/" className="flex items-center gap-2">
          <span className="grid h-7 w-7 place-items-center rounded-lg bg-[#FFD400]">
            <BeeMark className="h-5 w-5" />
          </span>
          <span className="text-sm font-black uppercase tracking-tight text-[#29261E]">TeenTechEd</span>
        </Link>
        {!hideHomeLink && (
          <Link to="/" className="text-sm font-semibold text-[#29261E]">
            Закрыть
          </Link>
        )}
      </div>

      {!hideHomeLink && (
        <Link
          to="/"
          className="absolute left-6 top-6 z-10 hidden items-center gap-1.5 rounded-pill bg-[#F4DD8C] px-3 py-1.5 text-xs font-semibold text-[#29261E] transition hover:bg-[#F9EDBA] sm:left-8 sm:top-8 sm:flex"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          На главную
        </Link>
      )}

      <div className="flex min-h-[calc(100dvh-60px)] items-center justify-center px-4 pb-16 sm:min-h-[100dvh] sm:px-6 sm:py-20">
        <div className={`w-full ${wide ? 'max-w-3xl' : 'max-w-[440px]'}`}>
          <div className="rounded-card border border-transparent p-0 sm:border-[#DED6C5] sm:bg-[#FFFCF4] sm:p-8">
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
