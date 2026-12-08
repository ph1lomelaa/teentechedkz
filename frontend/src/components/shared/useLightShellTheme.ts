import { useEffect } from 'react'
import { useTheme } from '@/contexts/ThemeContext'

// Radix отображает окна за пределами оболочки, поэтому токены нужны и на html.
export function useLightShellTheme() {
  const { theme } = useTheme()
  useEffect(() => {
    const root = document.documentElement
    let mounted = true
    const applyLightTheme = () => {
      if (!mounted) return
      root.dataset.crmTheme = 'light'
      root.dataset.theme = 'light'
    }
    applyLightTheme()
    // Эффект ThemeProvider при первом монтировании может выполниться позднее.
    Promise.resolve().then(applyLightTheme)
    return () => {
      mounted = false
      root.dataset.crmTheme = theme
      root.dataset.theme = theme
    }
  }, [theme])
}
