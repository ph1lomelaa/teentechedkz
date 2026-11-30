import { describe, expect, it } from 'vitest'
import { parseSse } from '@/api/assistant'
import { argsText } from './AnswerSources'

describe('argsText', () => {
  it('показывает параметры метрики по-русски', () => {
    const text = argsText(
      { metric: 'students', group_by: ['intake_year'], filters: { pipeline_status: 'active_work' }, period: 'last_week', top_n: 20 },
      'query_metric',
    )
    expect(text).toBe('метрика: students · разрез: intake_year · фильтры: pipeline_status = active_work · период: прошлая неделя · строк: 20')
  })

  it('пустые разрезы и фильтры не показывает', () => {
    expect(argsText({ metric: 'students', group_by: [], filters: {} }, 'query_metric')).toBe('метрика: students')
  })

  it('для остальных инструментов — как раньше', () => {
    expect(argsText({ student: 'S1', sql: 'select 1' }, 'get_note')).toBe('student: S1')
  })
})

describe('события display и status', () => {
  it('разбираются из потока', () => {
    const { events } = parseSse('data: {"type":"display","markdown":"**Учеников: 2**"}\n\ndata: {"type":"status","text":"Уточняю ответ…"}\n\n')
    expect(events.map((e) => e.type)).toEqual(['display', 'status'])
  })
})
