import { useEffect, useRef, useState } from 'react'
import type React from 'react'
import { Link } from 'react-router-dom'
import {
  Kanban,
  Users,
  Wallet,
  Mic,
  Send,
  Shield,
  CheckCircle2,
  type LucideIcon,
} from 'lucide-react'

const UNIVERSITIES = [
  'Tsinghua University',
  'Peking University',
  'Fudan University',
  'Zhejiang University',
  'Shanghai Jiao Tong University',
  'Technical University of Munich',
  'Heidelberg University',
  'RWTH Aachen University',
  'Seoul National University',
  'KAIST',
  'Yonsei University',
]

const FEATURES: { icon: LucideIcon; title: string; desc: string }[] = [
  {
    icon: Kanban,
    title: 'Единый пайплайн',
    desc: 'Все этапы — от первого звонка до зачисления — на одной канбан-доске. Ни один студент не потеряется.',
  },
  {
    icon: Users,
    title: 'Кабинет студента и ментора',
    desc: 'Студент видит свой прогресс, ментор — всю воронку. Без пересылки файлов и лишних созвонов.',
  },
  {
    icon: Wallet,
    title: 'Финансы под контролем',
    desc: 'Договоры, платежи и остатки — в одном дашборде. Всегда видно, кто и сколько должен.',
  },
  {
    icon: Mic,
    title: 'AI-конспекты встреч',
    desc: 'Запись превращается в транскрипт и конспект автоматически. Команда не тратит время на заметки.',
  },
  {
    icon: Send,
    title: 'Telegram-интеграция',
    desc: 'Уведомления и файлы приходят прямо в Telegram. Команда в курсе, не открывая CRM.',
  },
  {
    icon: Shield,
    title: 'Приватность по ролям',
    desc: 'Каждая роль видит только то, что ей нужно. Конфиденциальные заметки остаются внутри команды.',
  },
]

const STEPS = [
  { title: 'Заявка', desc: 'Студент оставляет заявку сам, или ментор добавляет его вручную.' },
  { title: 'Подготовка', desc: 'Документы, IELTS, мотивационное письмо — всё по чек-листу.' },
  { title: 'Подача', desc: 'Отправка в университеты и отслеживание статусов по каждой заявке.' },
  { title: 'Зачисление', desc: 'Виза, оплата и финальные документы — до самого оффера.' },
]

const FOR_MENTORS = [
  'Свои студенты, задачи и расписание — на одном экране',
  'AI-конспект после каждой встречи, без ручных заметок',
  'Уведомления о дедлайнах и статусах в Telegram',
  'Шаблоны документов и писем под рукой',
]

const FOR_OWNERS = [
  'Вся воронка целиком: на каком этапе каждый студент',
  'Финансы: договоры, платежи и остатки в одном дашборде',
  'Доступы по ролям — чувствительные данные под контролем',
  'Студенты в зоне риска видны до того, как станет поздно',
]

function scrollToId(e: React.MouseEvent<HTMLAnchorElement>, id: string) {
  e.preventDefault()
  document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' })
}

export function LandingPage() {
  const [scrolled, setScrolled] = useState(false)

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 8)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  return (
    <div className="min-h-screen overflow-hidden bg-[#FBF8EF] text-[#29261E]">
      <header
        className={`fixed top-0 z-50 w-full transition-colors duration-300 ${
          scrolled
            ? 'border-b border-[#DED6C5] bg-[#FBF8EF]/90 backdrop-blur-md'
            : 'border-b border-transparent bg-transparent'
        }`}
      >
        <div className="mx-auto flex h-16 max-w-[1200px] items-center justify-between gap-3 px-4 sm:px-6 md:px-8">
          <div className="flex items-center gap-2.5">
            <span className="grid h-7 w-7 place-items-center rounded-ctl bg-[#FFD400]">
              <BeeMark className="h-5 w-5" />
            </span>
            <span className="text-sm font-black uppercase tracking-tight">
              Teen Tech <span className="text-[#5E5645]">Ed</span>
            </span>
          </div>

          <nav className="hidden items-center gap-8 md:flex">
            {[
              ['features', 'Возможности'],
              ['how', 'Как работает'],
              ['for-whom', 'Для кого'],
            ].map(([id, label]) => (
              <a
                key={id}
                href={`#${id}`}
                onClick={(e) => scrollToId(e, id)}
                className="text-xs tracking-wide text-[#5E5645] transition-colors hover:text-[#29261E]"
              >
                {label}
              </a>
            ))}
            <Link
              to="/student"
              className="text-xs tracking-wide text-[#5E5645] transition-colors hover:text-[#29261E]"
            >
              Ученикам
            </Link>
          </nav>

          <Link to="/login" className="auth-primary-button h-9 px-4 text-xs uppercase tracking-[0.1em]">
            Войти
          </Link>
        </div>
      </header>

      {/* HERO */}
      <section className="relative px-4 pb-16 pt-28 text-center sm:px-6 sm:pb-20 sm:pt-32 md:px-8 md:pt-44">
        <div className="glow-pulse pointer-events-none absolute left-1/2 top-32 h-[560px] w-[560px] -translate-x-1/2 rounded-full bg-[#FFD400]/[0.12] blur-3xl" />

        <div className="relative mx-auto max-w-[1200px]">
          <HeroHeadline
            lines={['Ведём студентов', 'от заявки до зачисления']}
            accentLine={1}
          />

          <p className="mx-auto mb-8 max-w-[600px] text-base leading-relaxed text-[#5E5645] sm:mb-10 sm:text-lg">
            Пайплайн, документы, звонки и менторы — в одной системе.
          </p>

          <div className="mb-4 flex flex-col items-center justify-center gap-4 sm:flex-row">
            <Link to="/login" className="auth-primary-button h-12 px-7 text-sm">
              Войти в кабинет →
            </Link>
            <Link
              to="/join"
              className="inline-flex h-12 items-center justify-center rounded-ctl border border-[#29261E]/25 px-7 text-sm font-bold text-[#29261E] transition-all hover:-translate-y-0.5 hover:border-[#29261E] hover:bg-[#FFD400]/15"
            >
              Зарегистрироваться
            </Link>
          </div>

          <p className="mb-20 text-sm text-[#5E5645]">
            Для менторов: доступ откроется после одобрения администратора.{' '}
            <Link to="/student" className="font-semibold text-[#29261E] underline underline-offset-2 transition-colors hover:text-[#413C2E]">
              Вы ученик? Вам сюда →
            </Link>
          </p>

          <Reveal>
            <ProductMockup />
          </Reveal>
        </div>
      </section>

      {/* SOCIAL PROOF */}
      <section className="border-y border-[#DED6C5] bg-[#F4F1E8] py-10">
        <p className="mb-6 text-center text-[10px] font-bold uppercase tracking-[0.22em] text-[#5E5645]">
          Студенты поступают в
        </p>
        <UniversityMarquee names={UNIVERSITIES} />
      </section>

      {/* FEATURES */}
      <section id="features" className="scroll-mt-16 px-6 py-24 md:px-8 md:py-32">
        <div className="mx-auto max-w-[1200px]">
          <Reveal className="mb-14 text-center">
            <p className="mb-3 font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#5E5645]">Возможности</p>
            <h2 className="font-display text-3xl font-extrabold leading-[1.05] tracking-tight text-[#29261E] md:text-4xl">
              Всё для работы с абитуриентами
            </h2>
          </Reveal>

          <div className="grid grid-cols-1 gap-x-9 gap-y-7 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f, i) => (
              <Reveal key={f.title} delay={(i % 3) * 100}>
                <div className="border-t border-[#DED6C5] pt-3">
                  <p className="font-mono text-xs font-medium tracking-[0.18em] text-[#5E5645]">
                    {String(i + 1).padStart(2, '0')}
                  </p>
                  <h3 className="mt-2 text-lg font-bold tracking-tight text-[#29261E] sm:text-[22px]">{f.title}</h3>
                  <p className="mt-1.5 text-sm leading-relaxed text-[#5E5645]">{f.desc}</p>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* HOW IT WORKS */}
      <section id="how" className="scroll-mt-16 border-t border-[#DED6C5] px-6 py-24 md:px-8 md:py-32">
        <div className="mx-auto max-w-[1200px] rounded-[32px] bg-[#F9EDBA] px-6 py-10 sm:px-10 sm:py-12 md:rounded-[40px]">
          <Reveal className="mb-10">
            <p className="font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#5E5645]">Как это работает</p>
            <h2 className="mt-2 font-display text-3xl font-extrabold leading-[1.05] tracking-tight text-[#29261E] md:text-4xl">Четыре шага до зачисления</h2>
          </Reveal>

          <div className="grid grid-cols-1 gap-7 md:grid-cols-4 md:gap-8">
            {STEPS.map((step, i) => (
              <Reveal key={step.title} delay={i * 100}>
                <div className="border-t border-[#CDBD82] pt-3">
                  <span
                    className={
                      i === 0
                        ? 'inline-grid h-7 min-w-7 place-items-center rounded-full bg-[#29261E] px-2.5 font-mono text-xs text-[#FFFCF4]'
                        : 'inline-grid h-7 min-w-7 place-items-center rounded-full bg-[#FFFCF4] px-2.5 font-mono text-xs text-[#29261E]'
                    }
                  >
                    {String(i + 1).padStart(2, '0')}
                  </span>
                  <h3 className="mt-2 text-lg font-bold tracking-tight text-[#29261E]">{step.title}</h3>
                  <p className="mt-1.5 text-sm leading-relaxed text-[#5E5645]">{step.desc}</p>
                </div>
              </Reveal>
            ))}
          </div>
        </div>
      </section>

      {/* FOR WHOM */}
      <section id="for-whom" className="scroll-mt-16 border-t border-[#DED6C5] px-6 py-24 md:px-8 md:py-32">
        <div className="mx-auto max-w-[1200px]">
          <Reveal className="mb-14 text-center">
            <p className="mb-3 font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#5E5645]">Для кого</p>
            <h2 className="font-display text-3xl font-extrabold leading-[1.05] tracking-tight text-[#29261E] md:text-4xl">Каждому — своё рабочее место</h2>
          </Reveal>

          <Reveal>
            <div className="rounded-[32px] bg-[#DCE5C9] p-8 md:rounded-[40px] md:p-10">
              <div className="grid grid-cols-1 gap-8 md:grid-cols-2">
                {[
                  { title: 'Для менторов и консультантов', items: FOR_MENTORS },
                  { title: 'Для управляющих и владельцев', items: FOR_OWNERS },
                ].map((col) => (
                  <div key={col.title}>
                    <h3 className="mb-6 text-xl font-bold tracking-tight text-[#29261E]">{col.title}</h3>
                    <ul className="space-y-4">
                      {col.items.map((item) => (
                        <li key={item} className="flex items-start gap-3">
                          <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-[#3D4937]" strokeWidth={1.75} />
                          <span className="text-sm leading-relaxed text-[#3D4937]">{item}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </div>
          </Reveal>
        </div>
      </section>

      <footer className="border-t border-[#DED6C5] px-6 py-12 md:px-8">
        <div className="mx-auto flex max-w-[1200px] flex-col items-start justify-between gap-6 md:flex-row md:items-center">
          <div className="flex items-center gap-2.5">
            <span className="grid h-6 w-6 place-items-center rounded-ctl bg-[#FFD400]">
              <BeeMark className="h-4 w-4" />
            </span>
            <span className="text-xs font-medium tracking-tight text-[#29261E]">TeenTechEd</span>
          </div>
          <nav className="flex flex-wrap items-center gap-x-6 gap-y-2">
            <a
              href="#features"
              onClick={(e) => scrollToId(e, 'features')}
              className="text-xs text-[#5E5645] transition-colors hover:text-[#29261E]"
            >
              Возможности
            </a>
            <a
              href="#how"
              onClick={(e) => scrollToId(e, 'how')}
              className="text-xs text-[#5E5645] transition-colors hover:text-[#29261E]"
            >
              Как работает
            </a>
            <Link to="/student" className="text-xs text-[#5E5645] transition-colors hover:text-[#29261E]">
              Ученикам
            </Link>
            <Link to="/join" className="text-xs text-[#5E5645] transition-colors hover:text-[#29261E]">
              Зарегистрироваться
            </Link>
            <Link to="/login" className="text-xs text-[#5E5645] transition-colors hover:text-[#29261E]">
              Войти
            </Link>
          </nav>
          <p className="text-xs text-[#5E5645]">© 2026 TeenTechEd. Платформа сопровождения студентов.</p>
        </div>
      </footer>
    </div>
  )
}

/* Стилизованный макет канбан-доски: показываем продукт до регистрации,
   не завися от актуальности реальных скриншотов. */
function ProductMockup() {
  const columns: { title: string; cards: { name: string; tags: string[] }[] }[] = [
    {
      title: 'Заявка',
      cards: [
        { name: 'Аружан С.', tags: ['Звонок 14:00'] },
        { name: 'Данияр К.', tags: ['Китай', 'Бакалавр'] },
      ],
    },
    {
      title: 'Подготовка',
      cards: [
        { name: 'Томирис Ж.', tags: ['IELTS 7.0'] },
        { name: 'Алихан Б.', tags: ['Мотив. письмо'] },
      ],
    },
    {
      title: 'Подача',
      cards: [
        { name: 'Аяулым Н.', tags: ['Fudan', 'KAIST'] },
        { name: 'Тамерлан О.', tags: ['3 заявки'] },
      ],
    },
    {
      title: 'Зачисление',
      cards: [
        { name: 'Диас М.', tags: ['Виза ✓'] },
        { name: 'Инкар А.', tags: ['Оффер 🎉'] },
      ],
    },
  ]

  return (
    <div className="relative mx-auto max-w-[1000px] [perspective:1600px]">
      <div className="pointer-events-none absolute -inset-x-10 bottom-0 top-10 rounded-full bg-[#FFD400]/[0.1] blur-3xl" />
      <div className="relative overflow-hidden rounded-xl border border-[#DED6C5] bg-[#FFFCF4] shadow-[0_50px_100px_-20px_rgba(41,38,30,0.18)] [transform:rotateX(3deg)]">
        <div className="flex items-center gap-3 border-b border-[#DED6C5] bg-[#F4F1E8] px-4 py-2.5">
          <div className="flex gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-[#DED6C5]" />
            <span className="h-2.5 w-2.5 rounded-full bg-[#DED6C5]" />
            <span className="h-2.5 w-2.5 rounded-full bg-[#DED6C5]" />
          </div>
          <div className="mx-auto rounded-md bg-[#FFFCF4] px-4 py-1 text-[10px] tracking-wide text-[#5E5645]">
            teenteched.kz — Пайплайн
          </div>
          <div className="w-10" />
        </div>

        <div className="grid grid-cols-2 gap-3 p-4 text-left sm:grid-cols-4 sm:p-5">
          {columns.map((col) => (
            <div key={col.title} className="rounded-lg bg-[#F4F1E8] p-2.5">
              <div className="mb-2.5 flex items-center justify-between px-1">
                <span className="text-[10px] font-bold uppercase tracking-widest text-[#5E5645]">
                  {col.title}
                </span>
                <span className="rounded bg-[#FFD400]/35 px-1.5 text-[9px] font-black text-[#29261E]">
                  {col.cards.length}
                </span>
              </div>
              <div className="space-y-2">
                {col.cards.map((card) => (
                  <div key={card.name} className="rounded-md border border-[#DED6C5] bg-[#FFFCF4] p-2.5">
                    <div className="text-[11px] font-semibold text-[#29261E]">{card.name}</div>
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {card.tags.map((tag) => (
                        <span
                          key={tag}
                          className="rounded bg-[#DED6C5]/60 px-1.5 py-0.5 text-[9px] font-medium text-[#5E5645]"
                        >
                          {tag}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

/* Бесконечная бегущая строка с названиями университетов: дублируем список
   и анимируем трек на -50%, чтобы стык был незаметен. */
function UniversityMarquee({ names }: { names: string[] }) {
  return (
    <div className="marquee-mask relative overflow-hidden">
      <div className="marquee-track flex w-max items-center gap-12 whitespace-nowrap">
        {[...names, ...names].map((name, i) => (
          <span key={`${name}-${i}`} className="flex items-center gap-12">
            <span className="font-display text-2xl font-black uppercase tracking-tight text-[#5E5645] transition-colors hover:text-[#29261E] md:text-4xl">
              {name}
            </span>
            <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#FFD400]" />
          </span>
        ))}
      </div>
    </div>
  )
}

/* Заголовок героя: слова появляются с небольшим сдвигом по времени при монтировании.
   accentLine — индекс строки, которая красится в акцентный жёлтый. */
export function HeroHeadline({ lines, accentLine }: { lines: [string, string]; accentLine: 0 | 1 }) {
  const [mounted, setMounted] = useState(false)

  useEffect(() => {
    const raf = requestAnimationFrame(() => setMounted(true))
    return () => cancelAnimationFrame(raf)
  }, [])

  let wordIndex = 0

  return (
    <h1 className="mb-5 font-display text-[32px] font-black leading-[1.05] tracking-tight text-[#29261E] sm:mb-6 sm:text-[40px] md:text-[56px]">
      {lines.map((line, lineIdx) => (
        <span key={line} className={lineIdx === accentLine ? 'bg-[#FFD400] px-1' : undefined}>
          {line.split(' ').map((word, i) => {
            const delay = wordIndex * 45
            wordIndex += 1
            return (
              <span
                key={`${word}-${i}`}
                className={`inline-block whitespace-pre transition-all duration-500 ease-out motion-reduce:translate-y-0 motion-reduce:opacity-100 motion-reduce:transition-none ${
                  mounted ? 'translate-y-0 opacity-100' : 'translate-y-3 opacity-0'
                }`}
                style={{ transitionDelay: `${delay}ms` }}
              >
                {word}{i < line.split(' ').length - 1 ? ' ' : ''}
              </span>
            )
          })}
          {lineIdx < lines.length - 1 && <br />}
        </span>
      ))}
    </h1>
  )
}

export function Reveal({
  children,
  delay = 0,
  className = '',
}: {
  children: React.ReactNode
  delay?: number
  className?: string
}) {
  const ref = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(false)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setVisible(true)
          observer.disconnect()
        }
      },
      { threshold: 0.15 },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  return (
    <div
      ref={ref}
      style={{ transitionDelay: `${delay}ms` }}
      className={`transition-all duration-700 ease-out motion-reduce:translate-y-0 motion-reduce:opacity-100 motion-reduce:transition-none ${
        visible ? 'translate-y-0 opacity-100' : 'translate-y-6 opacity-0'
      } ${className}`}
    >
      {children}
    </div>
  )
}

export function BeeMark({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 48 48" fill="none" aria-hidden="true">
      <path d="M24 2.8 43 13.5v21L24 45.2 5 34.5v-21L24 2.8Z" fill="#080808" />
      <g stroke="white" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
        <path d="m19.4 13.3-2.2-3.7M28.6 13.3l2.2-3.7" />
        <path d="M24 15.3c-4.2 0-6.5 3.5-5.8 8.2.8 5.7 5.8 11.2 5.8 11.2s5-5.5 5.8-11.2c.7-4.7-1.6-8.2-5.8-8.2Z" />
        <path d="M18.8 20.3c-5.2-3.1-9.1-1.1-8.2 4.4.8 5.1 5.3 8.5 12.5 4.1M29.2 20.3c5.2-3.1 9.1-1.1 8.2 4.4-.8 5.1-5.3 8.5-12.5 4.1M19 21.4h10M19.6 26.7h8.8" />
      </g>
    </svg>
  )
}
