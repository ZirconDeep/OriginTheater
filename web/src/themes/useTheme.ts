import { createContext, useContext } from 'react'

import type { ColorMode, ResolvedColorScheme, ThemeDefinition } from './registry'

export type ThemeContextValue = {
  themes: ReadonlyArray<ThemeDefinition>
  activeTheme: ThemeDefinition
  storedThemeId: string
  colorMode: ColorMode
  effectiveColorScheme: ResolvedColorScheme
  themesDir: string
  isLoading: boolean
  isFetching: boolean
  isSaving: boolean
  saveError: unknown
  loadError: unknown
  setAppearance: (next: { themeId?: string; colorMode?: ColorMode }) => void
  refreshThemes: () => void
  clearSaveError: () => void
}

export const ThemeContext = createContext<ThemeContextValue | null>(null)

export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext)
  if (!ctx) {
    throw new Error('useTheme must be used inside ThemeProvider')
  }
  return ctx
}
