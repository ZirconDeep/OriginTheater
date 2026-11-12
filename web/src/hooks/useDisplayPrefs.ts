import { useEffect, useState } from 'react'

export type ChangeSetView = 'diff' | 'full' | 'summary' | 'narrative' | 'concepts'

export type DisplayPrefs = {
  changeSetView: ChangeSetView
  directorRailWidth: number | null
}

export const CHANGE_SET_VIEWS: Array<{ value: ChangeSetView; label: string }> = [
  { value: 'diff', label: '差异' },
  { value: 'full', label: '完整内容' },
  { value: 'summary', label: '变更摘要' },
  { value: 'narrative', label: '正文' },
  { value: 'concepts', label: '概念全文' },
]

const DEFAULT_DISPLAY_PREFS: DisplayPrefs = {
  changeSetView: 'diff',
  directorRailWidth: null,
}

const STORAGE_PREFIX = 'origintheater:display:'

function storageKey(worldId: string): string {
  return `${STORAGE_PREFIX}${worldId}`
}

function parseView(value: unknown): ChangeSetView {
  return CHANGE_SET_VIEWS.some((option) => option.value === value)
    ? (value as ChangeSetView)
    : DEFAULT_DISPLAY_PREFS.changeSetView
}

function parseWidth(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null
}

function readPrefs(worldId: string): DisplayPrefs {
  try {
    const raw = window.localStorage.getItem(storageKey(worldId))
    if (!raw) {
      return DEFAULT_DISPLAY_PREFS
    }
    const value = JSON.parse(raw) as Partial<DisplayPrefs>
    return {
      changeSetView: parseView(value.changeSetView),
      directorRailWidth: parseWidth(value.directorRailWidth),
    }
  } catch {
    return DEFAULT_DISPLAY_PREFS
  }
}

export function useDisplayPrefs(worldId: string) {
  const [prefs, setPrefs] = useState<DisplayPrefs>(() => readPrefs(worldId))

  useEffect(() => {
    try {
      window.localStorage.setItem(storageKey(worldId), JSON.stringify(prefs))
    } catch {
      // Storage can be unavailable (private mode); the panel still works.
    }
  }, [prefs, worldId])

  const update = (patch: Partial<DisplayPrefs>) =>
    setPrefs((current) => ({ ...current, ...patch }))

  return { prefs, update }
}
