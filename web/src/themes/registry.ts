import type { Appearance, ExternalTheme, ThemeLayout } from '../api/client'
import atelierManifest from './atelier/theme.json' with { type: 'json' }
import chronicleManifest from './chronicle/theme.json' with { type: 'json' }
import minimalManifest from './minimal/theme.json' with { type: 'json' }

export type ColorMode = Appearance['color_mode']
export type ThemeColorScheme = ExternalTheme['color_scheme']
export type ResolvedColorScheme = 'light' | 'dark'

export type ResolvedThemeLayout = {
  nav: NonNullable<ThemeLayout['nav']>
  story: NonNullable<ThemeLayout['story']>
  world_list: NonNullable<ThemeLayout['world_list']>
  density: NonNullable<ThemeLayout['density']>
}

export type ThemeDefinition = {
  id: string
  name: string
  description: string
  author: string
  version: string
  source: 'builtin' | 'external'
  colorScheme: ThemeColorScheme
  layout: ResolvedThemeLayout
  cssUrl: string | null
  valid: boolean
  error: string | null
  swatches?: {
    light: [string, string, string]
    dark: [string, string, string]
  }
}

export type CachedAppearance = {
  themeId: string
  colorMode: ColorMode
  colorScheme: ThemeColorScheme
  layout: ResolvedThemeLayout
  cssUrl: string | null
}

type BuiltinManifestJson = {
  id: string
  name: string
  description?: string
  author?: string
  version?: string
  color_scheme?: ThemeColorScheme
  layout?: ThemeLayout
}

export const APPEARANCE_STORAGE_KEY = 'origintheater:appearance'
export const DEFAULT_THEME_ID = 'atelier'
export const DEFAULT_COLOR_MODE: ColorMode = 'system'

export const DEFAULT_LAYOUT: ResolvedThemeLayout = {
  nav: 'left',
  story: 'split-right',
  world_list: 'cards',
  density: 'comfortable',
}

function normalizeLayout(raw?: ThemeLayout): ResolvedThemeLayout {
  return {
    nav: raw?.nav ?? DEFAULT_LAYOUT.nav,
    story: raw?.story ?? DEFAULT_LAYOUT.story,
    world_list: raw?.world_list ?? DEFAULT_LAYOUT.world_list,
    density: raw?.density ?? DEFAULT_LAYOUT.density,
  }
}

function fromBuiltinManifest(
  manifest: BuiltinManifestJson,
  swatches: NonNullable<ThemeDefinition['swatches']>,
): ThemeDefinition {
  return {
    id: manifest.id,
    name: manifest.name,
    description: manifest.description ?? '',
    author: manifest.author ?? '',
    version: manifest.version ?? '',
    source: 'builtin',
    colorScheme: manifest.color_scheme ?? 'auto',
    layout: normalizeLayout(manifest.layout),
    cssUrl: null,
    valid: true,
    error: null,
    swatches,
  }
}

export const BUILTIN_THEMES: ReadonlyArray<ThemeDefinition> = [
  fromBuiltinManifest(atelierManifest as BuiltinManifestJson, {
    light: ['#f4f3ef', '#ffffff', '#3250c8'],
    dark: ['#0f1117', '#181c27', '#7c9aff'],
  }),
  fromBuiltinManifest(chronicleManifest as BuiltinManifestJson, {
    light: ['#f3ede1', '#fbf8f1', '#9c4a2d'],
    dark: ['#161310', '#201b17', '#d98a5b'],
  }),
  fromBuiltinManifest(minimalManifest as BuiltinManifestJson, {
    light: ['#ffffff', '#f5f5f5', '#18181b'],
    dark: ['#121212', '#171717', '#e4e4e7'],
  }),
]

export function fromExternalTheme(item: ExternalTheme): ThemeDefinition {
  return {
    id: item.id,
    name: item.name,
    description: item.description ?? '',
    author: item.author ?? '',
    version: item.version ?? '',
    source: 'external',
    colorScheme: item.color_scheme ?? 'auto',
    layout: normalizeLayout(item.layout),
    cssUrl: item.css_url ?? null,
    valid: item.valid,
    error: item.error ?? null,
  }
}

export function fromCachedAppearance(cached: CachedAppearance): ThemeDefinition {
  return {
    id: cached.themeId,
    name: cached.themeId,
    description: '',
    author: '',
    version: '',
    source: cached.cssUrl ? 'external' : 'builtin',
    colorScheme: cached.colorScheme,
    layout: cached.layout,
    cssUrl: cached.cssUrl,
    valid: true,
    error: null,
  }
}

export function mergeThemes(external: ReadonlyArray<ExternalTheme> | undefined): ThemeDefinition[] {
  const mapped = (external ?? []).map(fromExternalTheme)
  return [...BUILTIN_THEMES, ...mapped]
}

export function resolveActiveTheme(
  themes: ReadonlyArray<ThemeDefinition>,
  requestedId: string | null | undefined,
): ThemeDefinition {
  if (requestedId) {
    const match = themes.find((item) => item.id === requestedId && item.valid)
    if (match) {
      return match
    }
  }
  return themes.find((item) => item.id === DEFAULT_THEME_ID) ?? BUILTIN_THEMES[0]
}

export function resolveEffectiveColorScheme(
  themeScheme: ThemeColorScheme,
  preference: ColorMode,
  systemPrefersDark: boolean,
): ResolvedColorScheme {
  if (themeScheme === 'light' || themeScheme === 'dark') {
    return themeScheme
  }
  if (preference === 'light' || preference === 'dark') {
    return preference
  }
  return systemPrefersDark ? 'dark' : 'light'
}

export function withReloadNonce(cssUrl: string | null, nonce: number): string | null {
  if (!cssUrl || nonce <= 0) {
    return cssUrl
  }
  const sep = cssUrl.includes('?') ? '&' : '?'
  return `${cssUrl}${sep}r=${nonce}`
}

export function toCachedAppearance(
  theme: ThemeDefinition,
  colorMode: ColorMode,
): CachedAppearance {
  return {
    themeId: theme.id,
    colorMode,
    colorScheme: theme.colorScheme,
    layout: theme.layout,
    cssUrl: theme.cssUrl,
  }
}

export function parseCachedAppearance(raw: string | null): CachedAppearance | null {
  if (!raw) {
    return null
  }
  try {
    const parsed = JSON.parse(raw) as Partial<CachedAppearance>
    if (typeof parsed?.themeId !== 'string' || !parsed.themeId) {
      return null
    }
    const cssUrl =
      typeof parsed.cssUrl === 'string' && parsed.cssUrl.startsWith('/api/appearance/themes/')
        ? parsed.cssUrl
        : null
    return {
      themeId: parsed.themeId,
      colorMode: parsed.colorMode ?? DEFAULT_COLOR_MODE,
      colorScheme: parsed.colorScheme ?? 'auto',
      layout: normalizeLayout(parsed.layout),
      cssUrl,
    }
  } catch {
    return null
  }
}
