import { render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { ThemeProvider } from '@/contexts/ThemeContext'
import { StudentPortalLayout } from './StudentPortalLayout'

vi.mock('@/contexts/AuthContext', () => ({
  useAuth: () => ({ user: { name: 'Ученик' }, logout: vi.fn(), can: () => true }),
}))
vi.mock('@/api', () => ({ notificationsApi: { list: async () => ({ unread_count: 0 }) } }))
vi.mock('@/components/shared/NotificationsBell', () => ({ NotificationsBell: () => null }))

describe('тема кабинета ученика', () => {
  it('остаётся светлой при тёмной теме приложения и восстанавливает её при выходе', async () => {
    window.localStorage.setItem('teenteched-theme-v2', 'dark')
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = render(
      <QueryClientProvider client={client}>
        <ThemeProvider><MemoryRouter><StudentPortalLayout>Содержимое</StudentPortalLayout></MemoryRouter></ThemeProvider>
      </QueryClientProvider>,
    )
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe('light'))
    expect(screen.getByText('Содержимое').closest('.portal')).toHaveAttribute('data-theme', 'light')
    expect(screen.queryByRole('button', { name: /включить.*тему/i })).not.toBeInTheDocument()
    view.unmount()
    expect(document.documentElement.dataset.theme).toBe('dark')
  })
})
