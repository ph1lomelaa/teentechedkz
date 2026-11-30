import React from 'react'
import { Link } from 'react-router-dom'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from '@/lib/utils'

/** Markdown ответа ассистента: токены темы (светлая и тёмная), таблицы с прокруткой, ссылки внутри платформы. */
const components: Components = {
  h1: ({ children }) => <h3 className="mt-5 mb-2 text-lg font-semibold text-ds-ink first:mt-0">{children}</h3>,
  h2: ({ children }) => <h3 className="mt-5 mb-2 text-base font-semibold text-ds-ink first:mt-0">{children}</h3>,
  h3: ({ children }) => <h4 className="mt-4 mb-1.5 text-[15px] font-semibold text-ds-ink first:mt-0">{children}</h4>,
  p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5 marker:text-ds-muted2">{children}</ul>,
  ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5 marker:text-ds-muted2">{children}</ol>,
  li: ({ children }) => <li className="pl-1">{children}</li>,
  strong: ({ children }) => <strong className="font-semibold text-ds-ink">{children}</strong>,
  em: ({ children }) => <em className="text-ds-muted not-italic">{children}</em>,
  hr: () => <hr className="my-4 border-ds-line" />,
  blockquote: ({ children }) => (
    <blockquote className="my-3 border-l-2 border-ds-accent pl-3 text-ds-muted">{children}</blockquote>
  ),
  code: ({ children, className }) =>
    className ? (
      <code className={cn('block overflow-x-auto rounded-xl bg-ds-panel2 p-3 font-mono text-[12.5px]', className)}>
        {children}
      </code>
    ) : (
      <code className="rounded-md bg-ds-panel2 px-1.5 py-0.5 font-mono text-[12.5px] text-ds-ink">{children}</code>
    ),
  a: ({ href, children }) =>
    href && href.startsWith('/') ? (
      <Link
        to={href}
        className="font-medium text-ds-accentText underline decoration-ds-accent/40 underline-offset-[3px] hover:decoration-ds-accent"
      >
        {children}
      </Link>
    ) : (
      <a href={href} target="_blank" rel="noreferrer" className="underline underline-offset-[3px]">
        {children}
      </a>
    ),
  table: ({ children }) => (
    <div className="my-3 overflow-x-auto rounded-2xl border border-ds-line">
      <table className="w-full border-collapse text-[13.5px]">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="bg-ds-panel2/70">{children}</thead>,
  th: ({ children, style }) => (
    <th
      style={style}
      className="whitespace-nowrap px-3 py-2 text-left text-[11px] font-semibold uppercase tracking-wider text-ds-muted"
    >
      {children}
    </th>
  ),
  tr: ({ children }) => <tr className="border-t border-ds-line first:border-t-0 hover:bg-ds-panel2/40">{children}</tr>,
  td: ({ children, style }) => (
    <td style={style} className="px-3 py-2 align-top tabular-nums text-ds-ink">
      {children}
    </td>
  ),
}

export function ChatMarkdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn('text-[15px] leading-7 text-ds-ink', className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  )
}

export default React.memo(ChatMarkdown)
