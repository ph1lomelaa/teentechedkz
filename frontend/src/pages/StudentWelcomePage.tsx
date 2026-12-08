import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { AlertTriangle } from 'lucide-react'
import { inviteApi, type InviteInfo } from '@/api/invite'
import { BeeMark } from '@/pages/LandingPage'

/**
 * Лендинг-приветствие для учеников: /welcome/:token
 * Сюда ведёт ссылка из приглашения. Рассказывает, что даёт кабинет,
 * и отправляет на /invite/:token задать пароль.
 */

const PORTAL_FEATURES: { n: string; title: string; desc: string }[] = [
  {
    n: '01',
    title: 'Roadmap поступления',
    desc: 'Весь путь до зачисления по шагам — всегда видно, что уже сделано и что дальше.',
  },
  {
    n: '02',
    title: 'Задачи и дедлайны',
    desc: 'Никаких «а когда сдавать IELTS?» — все задачи с датами в одном списке.',
  },
  {
    n: '03',
    title: 'Встречи с ментором',
    desc: 'Расписание встреч и конспекты после каждой — ничего не забудется.',
  },
  {
    n: '04',
    title: 'Документы',
    desc: 'Паспорт, сертификаты, эссе — всё в одном месте, без потерянных файлов в чатах.',
  },
  {
    n: '05',
    title: 'Университеты и стипендии',
    desc: 'Подборка программ и стипендий под вашу цель, со статусом по каждой заявке.',
  },
  {
    n: '06',
    title: 'Связь с командой',
    desc: 'Вопрос ментору — прямо из кабинета или в Telegram, как удобнее.',
  },
]

const STEPS = [
  { title: 'Активируйте доступ', desc: 'Нажмите кнопку и задайте свой пароль — это займёт минуту.' },
  { title: 'Загляните в roadmap', desc: 'Ментор уже собрал ваш план поступления — посмотрите шаги.' },
  { title: 'Двигайтесь к цели', desc: 'Выполняйте задачи, ходите на встречи и следите за прогрессом.' },
]

export function StudentWelcomePage() {
  const { token = '' } = useParams()
  const [checking, setChecking] = useState(true)
  const [info, setInfo] = useState<InviteInfo | null>(null)

  useEffect(() => {
    let alive = true
    inviteApi
      .get(token)
      .then((res) => {
        if (alive) setInfo(res)
      })
      .catch(() => {
        if (alive) setInfo({ valid: false })
      })
      .finally(() => {
        if (alive) setChecking(false)
      })
    return () => {
      alive = false
    }
  }, [token])

  const valid = info?.valid ?? false

  return (
    <div className="min-h-screen overflow-hidden bg-[#FBF8EF] text-[#29261E]">
      <header className="w-full px-4 py-4 sm:px-6 md:px-[70px]">
        <div className="mx-auto flex max-w-[1240px] items-center justify-between gap-3 pb-4">
          <div className="flex items-center gap-2.5">
            <span className="grid h-[30px] w-[30px] place-items-center rounded-lg bg-[#FFD400]">
              <BeeMark className="h-5 w-5" />
            </span>
            <span className="font-display text-lg font-extrabold tracking-tight text-[#29261E]">
              Teen Tech <span className="text-[#5E5645]">Ed</span>
            </span>
          </div>
          <Link
            to="/login"
            className="rounded-pill bg-[#F9EDBA] px-4 py-2.5 text-[13px] font-semibold text-[#29261E] transition hover:bg-[#F4DD8C] sm:px-5 sm:text-sm"
          >
            Уже есть доступ? Войти
          </Link>
        </div>
        <div className="mx-auto h-px max-w-[1240px] bg-[#DED6C5]" />
      </header>

      {/* HERO */}
      <section className="px-4 py-7 sm:px-6 md:px-[70px]">
        <div className="mx-auto max-w-[1240px] rounded-[32px] bg-[#DCE5C9] px-6 py-10 text-center sm:px-10 sm:py-12 md:rounded-[44px] md:px-14 md:py-[47px]">
          <p className="font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#3D4937]">
            Личное приглашение
          </p>
          <h1 className="mx-auto mt-4 max-w-[760px] font-display text-3xl font-extrabold leading-[1.1] tracking-tight text-[#29261E] sm:text-4xl md:text-[56px] md:leading-[1.05]">
            {checking || !valid ? (
              <>
                Ваш личный кабинет
                <br />
                поступления готов
              </>
            ) : (
              <>
                {info?.name}, ваш кабинет
                <br />
                поступления готов
              </>
            )}
          </h1>
          <p className="mx-auto mt-4 max-w-[640px] text-base leading-relaxed text-[#3D4937] sm:text-lg">
            Ментор пригласил вас в TeenTechEd — здесь весь ваш путь к университету:
            план, задачи, документы и встречи в одном месте.
          </p>

          {!checking && !valid ? (
            <div className="mx-auto mt-7 max-w-[520px] rounded-card border border-amber-600/30 bg-amber-50 px-5 py-4 text-left">
              <div className="flex items-start gap-3">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-700" />
                <p className="text-sm leading-relaxed text-amber-900">
                  Ссылка недействительна или уже использована. Попросите у ментора новую —
                  или, если пароль уже задан, просто{' '}
                  <Link to="/login" className="font-bold text-[#29261E] underline underline-offset-2">
                    войдите
                  </Link>
                  .
                </p>
              </div>
            </div>
          ) : (
            <div className="mt-7 flex flex-col items-center justify-center gap-4 sm:flex-row">
              <Link
                to={`/invite/${encodeURIComponent(token)}`}
                className="auth-primary-button h-12 px-8 text-sm"
              >
                Активировать доступ →
              </Link>
            </div>
          )}
        </div>
      </section>

      {/* WHAT'S INSIDE */}
      <section className="px-4 py-10 sm:px-6 md:px-[70px] md:py-[62px]">
        <div className="mx-auto max-w-[1240px]">
          <p className="font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#5E5645]">
            01 / ЧТО ВНУТРИ
          </p>
          <h2 className="mt-2 font-display text-3xl font-extrabold leading-[1.1] tracking-tight text-[#29261E] md:text-[40px]">
            Что вас ждёт внутри
          </h2>
          <div className="mt-8 grid grid-cols-1 gap-x-9 gap-y-7 sm:grid-cols-2 lg:grid-cols-3">
            {PORTAL_FEATURES.map((f) => (
              <div key={f.title} className="border-t border-[#DED6C5] pt-3">
                <p className="font-mono text-xs font-medium tracking-[0.18em] text-[#5E5645]">{f.n}</p>
                <h3 className="mt-2 text-lg font-semibold tracking-tight text-[#29261E] sm:text-[22px]">{f.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-[#5E5645]">{f.desc}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* STEPS */}
      <section className="px-4 pb-10 sm:px-6 md:px-[70px] md:pb-12">
        <div className="mx-auto max-w-[1240px] rounded-[28px] bg-[#F9EDBA] px-6 py-8 sm:px-9 sm:py-9 md:rounded-[40px]">
          <p className="font-mono text-xs font-medium uppercase tracking-[0.18em] text-[#5E5645]">
            02 / ДОСТУП
          </p>
          <h2 className="mt-2 font-display text-3xl font-extrabold leading-[1.1] tracking-tight text-[#29261E] md:text-[40px]">
            Как начать
          </h2>
          <div className="mt-6 grid grid-cols-1 gap-7 sm:grid-cols-3 sm:gap-8">
            {STEPS.map((step, i) => (
              <div key={step.title} className="border-t border-[#CDBD82] pt-3">
                <span
                  className={
                    i === 0
                      ? 'inline-grid h-7 min-w-7 place-items-center rounded-full bg-[#29261E] px-2.5 font-mono text-xs text-[#FFFCF4]'
                      : 'inline-grid h-7 min-w-7 place-items-center rounded-full bg-[#FFFCF4] px-2.5 font-mono text-xs text-[#29261E]'
                  }
                >
                  {String(i + 1).padStart(2, '0')}
                </span>
                <h3 className="mt-2 text-lg font-semibold tracking-tight text-[#29261E] sm:text-xl">{step.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-[#5E5645]">{step.desc}</p>
              </div>
            ))}
          </div>

          {valid && (
            <div className="mt-8">
              <Link
                to={`/invite/${encodeURIComponent(token)}`}
                className="auth-primary-button h-12 px-8 text-sm"
              >
                Активировать доступ →
              </Link>
            </div>
          )}
        </div>
      </section>

      <footer className="px-4 py-5 sm:px-6 md:px-[70px]">
        <div className="mx-auto max-w-[1240px] border-t border-[#DED6C5] pt-4">
          <div className="flex flex-col items-center justify-between gap-2 text-center sm:flex-row sm:text-left">
            <p className="font-display text-base font-extrabold text-[#29261E]">TeenTechEd</p>
            <p className="text-[13px] text-[#5E5645]">
              Возникли вопросы — напишите вашему ментору.
            </p>
          </div>
        </div>
      </footer>
    </div>
  )
}
