import React, { useState } from 'react'
import { Input } from '@/components/ui/primitives/input'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/primitives/select'
import { cn } from '@/lib/utils'

/**
 * Год поступления: список «прошлый год … +4» сдвигается сам каждый год,
 * пункт «Другой…» открывает ручной ввод (25.11.2026, ментору не хватало 2028).
 */
export const YEAR_MIN = 2000
export const YEAR_MAX = 2200
const OTHER = 'other'

export function yearOptions(now = new Date().getFullYear()): number[] {
  return Array.from({ length: 6 }, (_, i) => now - 1 + i)
}

export function isValidYear(value: number | null | undefined): value is number {
  return value != null && Number.isInteger(value) && value >= YEAR_MIN && value <= YEAR_MAX
}

type Props = {
  value: number | null
  onChange: (year: number | null) => void
  id?: string
  className?: string
  triggerClassName?: string
}

export const YearPicker: React.FC<Props> = ({ value, onChange, id, className, triggerClassName }) => {
  const base = yearOptions()
  // Год вне списка (старый ученик, шаблон 2023, вписанный вручную 2031) тоже
  // показываем пунктом, чтобы поле не выглядело пустым.
  const options = isValidYear(value) && !base.includes(value) ? [...base, value].sort((a, b) => a - b) : base
  const [manual, setManual] = useState(false)
  const [text, setText] = useState(value != null ? String(value) : '')

  if (manual) {
    const invalid = text !== '' && !isValidYear(Number(text))
    return (
      <div className={cn('flex items-center gap-2', className)}>
        <Input
          id={id}
          type="number"
          inputMode="numeric"
          min={YEAR_MIN}
          max={YEAR_MAX}
          step={1}
          autoFocus
          placeholder="Например, 2031"
          aria-label="Год поступления"
          aria-invalid={invalid || undefined}
          className={cn('h-10 w-36', invalid && 'border-red-500', triggerClassName)}
          value={text}
          onChange={(e) => {
            setText(e.target.value)
            const n = Number(e.target.value)
            onChange(e.target.value !== '' && isValidYear(n) ? n : null)
          }}
        />
        <button
          type="button"
          className="text-xs text-p-muted underline underline-offset-2 hover:text-p-text"
          onClick={() => {
            setManual(false)
            const fallback = isValidYear(value) ? value : base[2]
            setText(String(fallback))
            onChange(fallback)
          }}
        >
          Из списка
        </button>
      </div>
    )
  }

  return (
    <Select
      value={value != null ? String(value) : undefined}
      onValueChange={(v) => {
        if (v === OTHER) {
          setManual(true)
          setText(value != null ? String(value) : '')
          return
        }
        onChange(Number(v))
      }}
    >
      <SelectTrigger id={id} aria-label="Год поступления" className={cn('h-10', className, triggerClassName)}>
        <SelectValue placeholder="Год" />
      </SelectTrigger>
      <SelectContent>
        {options.map((y) => <SelectItem key={y} value={String(y)}>{y}</SelectItem>)}
        <SelectItem value={OTHER}>Другой…</SelectItem>
      </SelectContent>
    </Select>
  )
}
