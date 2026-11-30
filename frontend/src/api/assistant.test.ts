import { describe, expect, it } from 'vitest'
import { parseSse } from './assistant'

describe('parseSse', () => {
  it('собирает события, разрезанные между кусками потока', () => {
    const first = parseSse('data: {"type":"delta","text":"При"}\n\ndata: {"type":"del')
    expect(first.events).toEqual([{ type: 'delta', text: 'При' }])
    const second = parseSse(first.rest + 'ta","text":"вет"}\n\n')
    expect(second.events).toEqual([{ type: 'delta', text: 'вет' }])
    expect(second.rest).toBe('')
  })

  it('пропускает битый кусок и не останавливает поток', () => {
    const { events } = parseSse('data: {oops\n\ndata: {"type":"done","message_id":"1","truncated":false,"content":"ok","thread_title":"t"}\n\n')
    expect(events).toHaveLength(1)
    expect(events[0].type).toBe('done')
  })
})
