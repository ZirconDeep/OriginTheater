import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'

import { ApiError, api, queryKeys, type Appearance } from '../api/client'
import { syncDocumentBranding } from './brand'
import {
  APPEARANCE_STORAGE_KEY,
  DEFAULT_COLOR_MODE,
  DEFAULT_THEME_ID,
  fromCachedAppearance,
  mergeThemes,
  parseCachedAppearance,
  resolveActiveTheme,
  resolveEffectiveColorScheme,
  toCachedAppearance,
  withReloadNonce,
  type ColorMode,
  type ResolvedColorScheme,
  type ThemeDefinition,
} from './registry'
import { ThemeContext, type ThemeContextValue } from './useTheme'

const EXTERNAL_LINK_ID = 'ot-external-theme'

function readCached(): ReturnType<typeof parseCachedAppearance> {
  try {
    return parseCachedAppearance(window.localStorage.getItem(APPEARANCE_STORAGE_KEY))
  } catch {
    return null
  }
}

function syncExternalStylesheet(
  cssUrl: string | null,
  onReady: () => void,
): (() => void) | undefined {
  const existing = document.getElementById(EXTERNAL_LINK_ID) as HTMLLinkElement | null
  if (!cssUrl) {
    existing?.remove()
    return undefined
  }
  if (existing) {
    if (existing.getAttribute('href') !== cssUrl) {
      existing.addEventListener('load', onReady, { once: true })
      existing.setAttribute('href', cssUrl)
      return () => existing.removeEventListener('load', onReady)
    }
    return undefined
  }
  const link = document.createElement('link')
  link.id = EXTERNAL_LINK_ID
  link.rel = 'stylesheet'
  link.addEventListener('load', onReady, { once: true })
  link.href = cssUrl
  document.head.appendChild(link)
  return () => link.removeEventListener('load', onReady)
}

function applyThemeToDocument(
  theme: ThemeDefinition,
  colorMode: ColorMode,
  effectiveColorScheme: ResolvedColorScheme,
  reloadNonce: number,
): (() => void) | undefined {
  const root = document.documentElement
  root.dataset.theme = theme.id
  root.dataset.colorMode = colorMode
  root.dataset.colorScheme = effectiveColorScheme
  root.dataset.layoutNav = theme.layout.nav
  root.dataset.density = theme.layout.density
  root.style.colorScheme = effectiveColorScheme
  const syncBrand = () => syncDocumentBranding(document, effectiveColorScheme)
  const cleanup = syncExternalStylesheet(
    theme.source === 'external' ? withReloadNonce(theme.cssUrl, reloadNonce) : null,
    syncBrand,
  )
  syncBrand()
  return cleanup
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [cached] = useState(readCached)
  const [systemDark, setSystemDark] = useState(
    () => window.matchMedia('(prefers-color-scheme: dark)').matches,
  )
  const [reloadNonce, setReloadNonce] = useState(0)

  const appearanceQuery = useQuery({
    queryKey: queryKeys.appearance,
    queryFn: ({ signal }) => api.appearance(signal),
  })

  const themesQuery = useQuery({
    queryKey: queryKeys.themes,
    queryFn: ({ signal }) => api.themes(signal),
  })

  const saveMutation = useMutation({
    mutationFn: (payload: { theme_id: string; color_mode: ColorMode }) =>
      api.saveAppearance(payload),
    onMutate: async () => {
      await queryClient.cancelQueries({ queryKey: queryKeys.appearance })
    },
    onSuccess: (saved: Appearance) => {
      queryClient.setQueryData<Appearance>(queryKeys.appearance, saved)
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 404) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.themes })
      }
    },
  })

  const { mutate: saveMutate, reset: resetSaveError } = saveMutation

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (event: MediaQueryListEvent) => setSystemDark(event.matches)
    media.addEventListener('change', onChange)
    return () => media.removeEventListener('change', onChange)
  }, [])

  const themes = useMemo(
    () => mergeThemes(themesQuery.data?.themes),
    [themesQuery.data?.themes],
  )

  const hydrated = appearanceQuery.data !== undefined && themesQuery.data !== undefined
  const storedThemeId =
    appearanceQuery.data?.theme_id ?? cached?.themeId ?? DEFAULT_THEME_ID
  const colorMode: ColorMode =
    appearanceQuery.data?.color_mode ?? cached?.colorMode ?? DEFAULT_COLOR_MODE

  const activeTheme = useMemo(() => {
    if (!hydrated && cached) {
      const builtinMatch = themes.find((item) => item.id === cached.themeId && item.valid)
      if (builtinMatch) {
        return builtinMatch
      }
      if (cached.cssUrl) {
        return fromCachedAppearance(cached)
      }
    }
    return resolveActiveTheme(themes, storedThemeId)
  }, [themes, storedThemeId, hydrated, cached])

  const effectiveColorScheme = resolveEffectiveColorScheme(
    activeTheme.colorScheme,
    colorMode,
    systemDark,
  )

  // Keep `index.html`'s cached attributes/stylesheet until both appearance and
  // themes load, avoiding initial external-theme layout bounce and cache clobbering.
  useEffect(() => {
    if (!hydrated) {
      return
    }
    const cleanup = applyThemeToDocument(
      activeTheme,
      colorMode,
      effectiveColorScheme,
      reloadNonce,
    )
    try {
      window.localStorage.setItem(
        APPEARANCE_STORAGE_KEY,
        JSON.stringify(toCachedAppearance(activeTheme, colorMode)),
      )
    } catch {
      // Storage can be unavailable; theme still applies in memory.
    }
    return cleanup
  }, [hydrated, activeTheme, colorMode, effectiveColorScheme, reloadNonce])

  const setAppearance = useCallback(
    (next: { themeId?: string; colorMode?: ColorMode }) => {
      saveMutate({
        theme_id: next.themeId ?? activeTheme.id,
        color_mode: next.colorMode ?? colorMode,
      })
    },
    [activeTheme.id, colorMode, saveMutate],
  )

  const refreshThemes = useCallback(() => {
    resetSaveError()
    setReloadNonce((n) => n + 1)
    void queryClient.invalidateQueries({ queryKey: queryKeys.themes })
  }, [queryClient, resetSaveError])

  const clearSaveError = useCallback(() => {
    resetSaveError()
  }, [resetSaveError])

  const isLoading = appearanceQuery.isPending || themesQuery.isPending
  const loadError = appearanceQuery.error ?? themesQuery.error

  const value = useMemo<ThemeContextValue>(
    () => ({
      themes,
      activeTheme,
      storedThemeId,
      colorMode,
      effectiveColorScheme,
      themesDir: themesQuery.data?.themes_dir ?? 'data/themes',
      isLoading,
      isFetching: themesQuery.isFetching,
      isSaving: saveMutation.isPending,
      saveError: saveMutation.error,
      loadError,
      setAppearance,
      refreshThemes,
      clearSaveError,
    }),
    [
      themes,
      activeTheme,
      storedThemeId,
      colorMode,
      effectiveColorScheme,
      themesQuery.data?.themes_dir,
      isLoading,
      themesQuery.isFetching,
      loadError,
      saveMutation.isPending,
      saveMutation.error,
      setAppearance,
      refreshThemes,
      clearSaveError,
    ],
  )

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}
