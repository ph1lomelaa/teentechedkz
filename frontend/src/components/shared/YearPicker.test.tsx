import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import { YearPicker, isValidYear, yearOptions } from './YearPicker'

describe('YearPicker', () => {
  it('list moves with the current year: last year … +4', () => {
    expect(yearOptions(2026)).toEqual([2025, 2026, 2027, 2028, 2029, 2030])
  })

  it('validates manual input', () => {
    expect(isValidYear(2028)).toBe(true)
    expect(isValidYear(1999)).toBe(false)
    expect(isValidYear(2201)).toBe(false)
    expect(isValidYear(2028.5)).toBe(false)
    expect(isValidYear(null)).toBe(false)
  })

  it('shows a year outside the list instead of an empty field', () => {
    render(<YearPicker value={2035} onChange={() => {}} />)
    expect(screen.getByRole('combobox', { name: 'Год поступления' })).toHaveTextContent('2035')
  })
})
