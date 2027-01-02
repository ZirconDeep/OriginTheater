import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { ExternalTheme } from '../api/client'
import {
  BUILTIN_THEMES,
  fromCachedAppearance,
  mergeThemes,
  parseCachedAppearance,
  resolveActiveTheme,
  resolveEffectiveColorScheme,
  toCachedAppearance,
  withReloadNonce,
} from './registry.ts'

test('built-in themes load directly from theme.json manifests', () => {
  assert.deepEqual(
    BUILTIN_THEMES.map((item) => item.id),
    ['atelier', 'chronicle', 'minimal'],
  )
  assert.equal(BUILTIN_THEMES[1].layout.nav, 'top')
  assert.equal(BUILTIN_THEMES[1].layout.story, 'drawer-right')
  assert.equal(BUILTIN_THEMES[2].layout.world_list, 'list')
})

test('resolves requested valid external theme and falls back to atelier when missing or broken', () => {
  const external: ExternalTheme[] = [
    {
      id: 'velvet',
      dir_name: 'velvet',
      name: '丝绒',
      description: '',
      author: '',
      version: '',
      color_scheme: 'dark',
      layout: { nav: 'top', story: 'drawer-right', world_list: 'cards', density: 'spacious' },
      css_url: '/api/appearance/themes/velvet/assets/theme.css?v=1',
      valid: true,
      error: null,
    },
    {
      id: 'broken',
      dir_name: 'broken',
      name: 'broken',
      description: '',
      author: '',
      version: '',
      color_scheme: 'auto',
      layout: { nav: 'left', story: 'split-right', world_list: 'cards', density: 'comfortable' },
      css_url: null,
      valid: false,
      error: 'bad manifest',
    },
  ]
  const all = mergeThemes(external)
  assert.equal(resolveActiveTheme(all, 'velvet').id, 'velvet')
  assert.equal(resolveActiveTheme(all, 'chronicle').id, 'chronicle')
  assert.equal(resolveActiveTheme(all, 'broken').id, 'atelier')
  assert.equal(resolveActiveTheme(all, 'removed-theme').id, 'atelier')
})

test('effective color scheme respects single-scheme themes and system preference', () => {
  assert.equal(resolveEffectiveColorScheme('dark', 'light', false), 'dark')
  assert.equal(resolveEffectiveColorScheme('light', 'dark', true), 'light')
  assert.equal(resolveEffectiveColorScheme('auto', 'dark', false), 'dark')
  assert.equal(resolveEffectiveColorScheme('auto', 'light', true), 'light')
  assert.equal(resolveEffectiveColorScheme('auto', 'system', true), 'dark')
  assert.equal(resolveEffectiveColorScheme('auto', 'system', false), 'light')
})

test('withReloadNonce appends a cache-busting query param only when nonce > 0', () => {
  assert.equal(
    withReloadNonce('/api/appearance/themes/a/assets/theme.css?v=1', 0),
    '/api/appearance/themes/a/assets/theme.css?v=1',
  )
  assert.equal(
    withReloadNonce('/api/appearance/themes/a/assets/theme.css?v=1', 2),
    '/api/appearance/themes/a/assets/theme.css?v=1&r=2',
  )
  assert.equal(
    withReloadNonce('/api/appearance/themes/a/assets/theme.css', 1),
    '/api/appearance/themes/a/assets/theme.css?r=1',
  )
  assert.equal(withReloadNonce(null, 3), null)
})

test('cached appearance round-trips safely and rejects non-theme stylesheet URLs', () => {
  const snapshot = toCachedAppearance(BUILTIN_THEMES[1], 'dark')
  const parsed = parseCachedAppearance(JSON.stringify(snapshot))
  assert.deepEqual(parsed, snapshot)

  const tampered = parseCachedAppearance(
    JSON.stringify({ ...snapshot, cssUrl: 'https://evil.example/a.css' }),
  )
  assert.equal(tampered?.cssUrl, null)
  assert.equal(parseCachedAppearance('{invalid'), null)

  const cachedExternal = parseCachedAppearance(
    JSON.stringify({
      themeId: 'velvet',
      colorMode: 'dark',
      colorScheme: 'dark',
      layout: { nav: 'top', story: 'drawer-right', world_list: 'list', density: 'spacious' },
      cssUrl: '/api/appearance/themes/velvet/assets/theme.css?v=1',
    }),
  )
  assert.ok(cachedExternal)
  const optimistic = fromCachedAppearance(cachedExternal)
  assert.equal(optimistic.source, 'external')
  assert.equal(optimistic.layout.nav, 'top')
  assert.equal(optimistic.layout.story, 'drawer-right')
  assert.equal(optimistic.cssUrl, '/api/appearance/themes/velvet/assets/theme.css?v=1')
})
