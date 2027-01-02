import { useEffect, useState, type CSSProperties } from 'react'

import { ErrorAlert } from '../components/ErrorAlert'
import {
  CheckIcon,
  ChevronDownIcon,
  MonitorIcon,
  MoonIcon,
  RefreshIcon,
  SunIcon,
} from '../components/icons'
import { useTheme } from '../themes/useTheme'
import type { ColorMode, ThemeDefinition } from '../themes/registry'

const NAV_LABELS: Record<ThemeDefinition['layout']['nav'], string> = {
  left: '左侧栏',
  top: '顶栏',
  bottom: '底栏',
}

const STORY_LABELS: Record<ThemeDefinition['layout']['story'], string> = {
  'split-right': '右导演栏',
  'split-left': '左导演栏',
  'drawer-right': '导演抽屉',
  stacked: '上下分栏',
}

const WORLD_LIST_LABELS: Record<ThemeDefinition['layout']['world_list'], string> = {
  list: '列表',
  cards: '卡片网格',
}

const COLOR_MODES: Array<{ value: ColorMode; label: string; icon: () => React.JSX.Element }> = [
  { value: 'system', label: '跟随系统', icon: MonitorIcon },
  { value: 'light', label: '浅色', icon: SunIcon },
  { value: 'dark', label: '深色', icon: MoonIcon },
]

function ThemeWireframe({
  theme,
  scheme,
}: {
  theme: ThemeDefinition
  scheme: 'light' | 'dark'
}) {
  const palette = theme.swatches?.[scheme]
  const style: CSSProperties | undefined = palette
    ? ({
        '--preview-bg': palette[0],
        '--preview-surface': palette[1],
        '--preview-accent': palette[2],
      } as CSSProperties)
    : undefined

  return (
    <div
      className="theme-preview"
      data-preview-nav={theme.layout.nav}
      data-preview-story={theme.layout.story}
      style={style}
      aria-hidden="true"
    >
      <div className="theme-preview-nav">
        <span className="theme-preview-dot" />
        <span className="theme-preview-bar" />
        <span className="theme-preview-bar short" />
      </div>
      <div className="theme-preview-body">
        <div className="theme-preview-story">
          <span className="theme-preview-line title" />
          <span className="theme-preview-card" />
          <span className="theme-preview-card small" />
        </div>
        <div className="theme-preview-director">
          <span className="theme-preview-line" />
          <span className="theme-preview-line short" />
        </div>
      </div>
    </div>
  )
}

function ThemeCard({
  theme,
  active,
  storedMatch,
  disabled,
  scheme,
  onSelect,
}: {
  theme: ThemeDefinition
  active: boolean
  storedMatch: boolean
  disabled: boolean
  scheme: 'light' | 'dark'
  onSelect: () => void
}) {
  const previewScheme =
    theme.colorScheme === 'light' || theme.colorScheme === 'dark' ? theme.colorScheme : scheme
  const canApply = !disabled && theme.valid && !(active && storedMatch)

  return (
    <article
      className={`theme-card${active ? ' active' : ''}${theme.valid ? '' : ' invalid'}`}
      data-slot="theme-card"
    >
      <ThemeWireframe theme={theme} scheme={previewScheme} />
      <div className="theme-card-body">
        <div className="theme-card-head">
          <h4>{theme.name}</h4>
          <div className="theme-card-badges">
            {active && (
              <span className="badge badge-accent">
                <CheckIcon />
                {storedMatch ? '使用中' : '回退中'}
              </span>
            )}
            {theme.source === 'external' && <span className="badge">本地</span>}
          </div>
        </div>
        {theme.description && <p className="theme-card-desc">{theme.description}</p>}
        <div className="theme-card-tags">
          <span className="theme-tag">{NAV_LABELS[theme.layout.nav]}</span>
          <span className="theme-tag">{STORY_LABELS[theme.layout.story]}</span>
          <span className="theme-tag">{WORLD_LIST_LABELS[theme.layout.world_list]}</span>
        </div>
        {theme.error && (
          <p className="error theme-card-error" role="alert">
            {theme.error}
          </p>
        )}
        <div className="theme-card-footer">
          <span className="settings-tech">
            {theme.id}
            {theme.version ? ` · v${theme.version}` : ''}
          </span>
          <button
            type="button"
            className={active && storedMatch ? 'btn-secondary settings-mini' : 'btn-primary settings-mini'}
            disabled={!canApply}
            onClick={onSelect}
          >
            {active && storedMatch ? '当前主题' : '应用'}
          </button>
        </div>
      </div>
    </article>
  )
}

export function AppearanceSettingsPage() {
  const {
    themes,
    activeTheme,
    storedThemeId,
    colorMode,
    effectiveColorScheme,
    themesDir,
    isLoading,
    isFetching,
    isSaving,
    loadError,
    saveError,
    setAppearance,
    refreshThemes,
    clearSaveError,
  } = useTheme()

  const [themesOpen, setThemesOpen] = useState(false)

  useEffect(() => clearSaveError, [clearSaveError])

  const builtin = themes.filter((item) => item.source === 'builtin')
  const external = themes.filter((item) => item.source === 'external')
  const schemeLocked = activeTheme.colorScheme !== 'auto'
  const fallbackActive = !isLoading && !loadError && storedThemeId !== activeTheme.id
  const controlsDisabled = isLoading || isSaving

  return (
    <section className="settings-page appearance-page" data-slot="appearance-page">
      <div className="page-header">
        <h1>外观</h1>
      </div>

      <ErrorAlert error={loadError} prefix="读取外观设置失败：" />
      <ErrorAlert error={saveError} prefix="保存外观失败：" />

      {fallbackActive && (
        <div className="settings-banner" role="status">
          <p>
            已保存的主题 <code>{storedThemeId}</code> 当前不可用，已临时回退至「{activeTheme.name}」。
          </p>
          <button
            type="button"
            className="settings-mini"
            disabled={controlsDisabled}
            onClick={() => setAppearance({ themeId: activeTheme.id })}
          >
            保存为「{activeTheme.name}」
          </button>
        </div>
      )}

      <section className="appearance-option-card" data-slot="appearance-color-mode">
        <div className="appearance-option-title">
          <h2>明暗模式</h2>
          {schemeLocked && (
            <span className="badge">
              仅{activeTheme.colorScheme === 'dark' ? '深色' : '浅色'}
            </span>
          )}
        </div>
        <div className="segmented-control" role="radiogroup" aria-label="明暗模式">
          {COLOR_MODES.map((option) => {
            const IconComp = option.icon
            const selected = colorMode === option.value
            return (
              <button
                key={option.value}
                type="button"
                role="radio"
                aria-checked={selected}
                className={selected ? 'segmented-item active' : 'segmented-item'}
                disabled={controlsDisabled || schemeLocked}
                title={
                  schemeLocked
                    ? `当前主题仅支持${activeTheme.colorScheme === 'dark' ? '深色' : '浅色'}模式`
                    : option.label
                }
                onClick={() => {
                  if (!selected) {
                    setAppearance({ colorMode: option.value })
                  }
                }}
              >
                <IconComp />
                <span>{option.label}</span>
              </button>
            )
          })}
        </div>
      </section>

      <section
        className={`appearance-option-card appearance-theme-card${themesOpen ? ' is-open' : ''}`}
        data-slot="appearance-themes"
      >
        <h2 className="appearance-theme-heading">
          <button
            type="button"
            className="appearance-theme-toggle"
            aria-expanded={themesOpen}
            aria-controls="appearance-themes-panel"
            onClick={() => setThemesOpen((open) => !open)}
          >
            <span className="appearance-option-heading">主题</span>
            <span className="appearance-theme-summary">
              <span className="appearance-theme-current">{activeTheme.name}</span>
              {activeTheme.source === 'external' && <span className="badge">本地</span>}
              {fallbackActive && <span className="badge badge-warning">回退中</span>}
              <ChevronDownIcon className="appearance-theme-chevron" />
            </span>
          </button>
        </h2>

        {themesOpen && (
          <div className="appearance-theme-panel" id="appearance-themes-panel">
            <div className="appearance-subgroup">
              <div className="appearance-subgroup-head">
                <h3>内置主题</h3>
              </div>
              <div className="theme-grid">
                {builtin.map((theme) => {
                  const isActive =
                    theme.valid && activeTheme.id === theme.id && activeTheme.source === theme.source
                  return (
                    <ThemeCard
                      key={theme.id}
                      theme={theme}
                      active={isActive}
                      storedMatch={!fallbackActive}
                      disabled={controlsDisabled}
                      scheme={effectiveColorScheme}
                      onSelect={() => setAppearance({ themeId: theme.id })}
                    />
                  )
                })}
              </div>
            </div>

            <div className="appearance-subgroup">
              <div className="appearance-subgroup-head">
                <h3>本地主题</h3>
                <div className="appearance-subgroup-tools">
                  <code className="settings-tech">{themesDir}</code>
                  <button
                    type="button"
                    className="btn-secondary settings-mini"
                    disabled={isFetching}
                    onClick={refreshThemes}
                  >
                    <RefreshIcon />
                    <span>{isFetching ? '扫描中…' : '重新扫描'}</span>
                  </button>
                </div>
              </div>
              {external.length === 0 ? (
                <div className="empty-state">
                  <p className="meta">未发现本地主题</p>
                </div>
              ) : (
                <div className="theme-grid">
                  {external.map((theme) => {
                    const isActive =
                      theme.valid && activeTheme.id === theme.id && activeTheme.source === theme.source
                    return (
                      <ThemeCard
                        key={`${theme.source}:${theme.id}`}
                        theme={theme}
                        active={isActive}
                        storedMatch={!fallbackActive}
                        disabled={controlsDisabled}
                        scheme={effectiveColorScheme}
                        onSelect={() => setAppearance({ themeId: theme.id })}
                      />
                    )
                  })}
                </div>
              )}
            </div>
          </div>
        )}
      </section>
    </section>
  )
}
