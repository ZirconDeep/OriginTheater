import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  FAVICON_LINK_ID,
  THEME_COLOR_META_ID,
  buildThemedFaviconSvg,
  syncDocumentBranding,
  toSvgDataUrl,
} from './brand.ts'

test('buildThemedFaviconSvg embeds active theme accent and foreground tokens', () => {
  const lightSvg = buildThemedFaviconSvg('#3250c8', '#ffffff', 'light')
  assert.match(lightSvg, /fill="#3250c8"/)
  assert.match(lightSvg, /stroke="#ffffff" stroke-opacity="0\.68"/)
  assert.match(lightSvg, /d="M14 24H50M32 24V51\.5"/)

  const darkSvg = buildThemedFaviconSvg('#d98a5b', '#1a130e', 'dark')
  assert.match(darkSvg, /fill="#d98a5b"/)
  assert.match(darkSvg, /stroke="#1a130e" stroke-opacity="0\.58"/)
})

test('toSvgDataUrl produces a valid encoded SVG data URI', () => {
  const svg = buildThemedFaviconSvg('#3250c8', '#ffffff', 'light')
  const url = toSvgDataUrl(svg)
  assert.ok(url.startsWith('data:image/svg+xml,'))
  assert.equal(decodeURIComponent(url.slice('data:image/svg+xml,'.length)), svg)
})

test('syncDocumentBranding updates #ot-favicon and #ot-theme-color from theme tokens', () => {
  const faviconEl = { id: FAVICON_LINK_ID, href: '/favicon.svg' }
  const themeColorEl = { id: THEME_COLOR_META_ID, content: '#eceae3' }
  const vars: Record<string, string> = {
    '--ot-accent': '#9c4a2d',
    '--ot-text-on-accent': '#fdfaf4',
    '--ot-bg-nav': '#f8f3e9',
  }
  const fakeDoc = {
    documentElement: {},
    defaultView: {
      getComputedStyle: () => ({
        getPropertyValue: (name: string) => vars[name] ?? '',
      }),
    },
    getElementById: (id: string) => {
      if (id === FAVICON_LINK_ID) return faviconEl
      if (id === THEME_COLOR_META_ID) return themeColorEl
      return null
    },
  } as unknown as Document

  syncDocumentBranding(fakeDoc, 'light')
  assert.ok(faviconEl.href.startsWith('data:image/svg+xml,'))
  assert.match(decodeURIComponent(faviconEl.href), /fill="#9c4a2d"/)
  assert.equal(themeColorEl.content, '#f8f3e9')
})
