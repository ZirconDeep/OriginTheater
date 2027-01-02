import type { ResolvedColorScheme } from './registry'

export const FAVICON_LINK_ID = 'ot-favicon'
export const THEME_COLOR_META_ID = 'ot-theme-color'

/**
 * Build the symmetrical interlocked O + T favicon SVG tinted with the active
 * theme's `--ot-accent` and `--ot-text-on-accent` tokens.
 */
export function buildThemedFaviconSvg(
  accent: string,
  onAccent: string,
  colorScheme: ResolvedColorScheme,
): string {
  const bg = accent.trim()
  const fg = onAccent.trim()
  const ringOpacity = colorScheme === 'dark' ? '0.58' : '0.68'
  return [
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">',
    `<rect x="2" y="2" width="60" height="60" rx="15" fill="${bg}"/>`,
    `<path d="M21 16.5A19 19 0 0 1 43 16.5" stroke="${fg}" stroke-opacity="${ringOpacity}" stroke-width="5" stroke-linecap="round"/>`,
    `<path d="M13 31.5A19 19 0 0 0 24.5 49.5" stroke="${fg}" stroke-opacity="${ringOpacity}" stroke-width="5" stroke-linecap="round"/>`,
    `<path d="M51 31.5A19 19 0 0 1 39.5 49.5" stroke="${fg}" stroke-opacity="${ringOpacity}" stroke-width="5" stroke-linecap="round"/>`,
    `<path d="M14 24H50M32 24V51.5" stroke="${fg}" stroke-width="5.2" stroke-linecap="round"/>`,
    '</svg>',
  ].join('')
}

export function toSvgDataUrl(svg: string): string {
  return `data:image/svg+xml,${encodeURIComponent(svg)}`
}

/**
 * Sync `#ot-favicon` and `#ot-theme-color` (declared in `web/index.html`) to
 * the active theme's computed CSS custom properties.
 */
export function syncDocumentBranding(
  doc: Document,
  colorScheme: ResolvedColorScheme,
): void {
  const styles = doc.defaultView!.getComputedStyle(doc.documentElement)
  const accent = styles.getPropertyValue('--ot-accent').trim()
  const onAccent = styles.getPropertyValue('--ot-text-on-accent').trim()
  const navBg = styles.getPropertyValue('--ot-bg-nav').trim()

  const iconLink = doc.getElementById(FAVICON_LINK_ID) as HTMLLinkElement | null
  if (iconLink && accent && onAccent) {
    iconLink.href = toSvgDataUrl(buildThemedFaviconSvg(accent, onAccent, colorScheme))
  }

  const meta = doc.getElementById(THEME_COLOR_META_ID) as HTMLMetaElement | null
  if (meta && navBg) {
    meta.content = navBg
  }
}
