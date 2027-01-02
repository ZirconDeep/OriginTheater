import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from 'react'
import { Link, NavLink } from 'react-router-dom'

import { api, refreshWorld, type Mode } from '../api/client'
import { useRun } from '../hooks/useRun'
import { useTheme } from '../themes/useTheme'
import { ErrorAlert } from './ErrorAlert'
import {
  BrandIcon,
  HistoryIcon,
  ModeIcon,
  ModelsIcon,
  PaletteIcon,
  PluginsIcon,
  PromptsIcon,
  RefreshIcon,
  StateIcon,
  WorldsIcon,
} from './icons'

const NAV_WIDTH_KEY = 'origintheater.nav-width'
const NAV_MIN_WIDTH = 144
const NAV_MAX_WIDTH = 320
const NAV_MIN_CONTENT = 320
const NAV_DEFAULT_WIDTH = 208

function clampToRange(value: number): number {
  return Math.round(Math.min(NAV_MAX_WIDTH, Math.max(NAV_MIN_WIDTH, value)))
}

function readStoredWidth(): number | null {
  try {
    const raw = window.localStorage.getItem(NAV_WIDTH_KEY)
    if (raw === null) {
      return null
    }
    const parsed = Number.parseInt(raw, 10)
    return Number.isFinite(parsed) ? clampToRange(parsed) : null
  } catch {
    return null
  }
}

const navItemClassName = ({ isActive }: { isActive: boolean }) =>
  isActive ? 'app-nav-item active' : 'app-nav-item'

type Props = {
  worldId: string | null
  opened: boolean
}

export function AppNav({ worldId, opened }: Props) {
  const queryClient = useQueryClient()
  const { activeTheme } = useTheme()
  const navLayout = activeTheme.layout.nav
  const isLeftRail = navLayout === 'left'
  const [width, setWidth] = useState<number | null>(readStoredWidth)
  const [dragWidth, setDragWidth] = useState<number | null>(null)
  const navRef = useRef<HTMLElement>(null)
  const disposeDragRef = useRef<(() => void) | null>(null)

  const runQuery = useRun(worldId ?? '', worldId !== null && opened)
  const mode = runQuery.data?.mode ?? null
  const pending = runQuery.data?.pending_change_set ?? null
  const busy = runQuery.data?.busy ?? false
  const manualChangesCount = runQuery.data?.manual_changes_count ?? 0

  const modeMutation = useMutation({
    mutationFn: (next: Mode) => api.setMode(worldId as string, next),
    onSuccess: () => {
      if (worldId !== null) {
        refreshWorld(queryClient, worldId)
      }
    },
  })

  useEffect(() => () => disposeDragRef.current?.(), [])

  useEffect(() => {
    if (width === null) {
      return
    }
    try {
      window.localStorage.setItem(NAV_WIDTH_KEY, String(width))
    } catch {
      // Storage can be unavailable; the width then simply stays in memory.
    }
  }, [width])

  const clampToAvailable = useCallback((value: number): number => {
    const available = navRef.current?.parentElement?.getBoundingClientRect().width
    const max =
      available === undefined
        ? NAV_MAX_WIDTH
        : Math.max(NAV_MIN_WIDTH, Math.min(NAV_MAX_WIDTH, available - NAV_MIN_CONTENT))
    return Math.round(Math.min(max, Math.max(NAV_MIN_WIDTH, value)))
  }, [])

  // Keep a stored width inside the viewport only when left rail is actually wide.
  useEffect(() => {
    const onResize = () => {
      if (!isLeftRail || !window.matchMedia('(min-width: 64rem)').matches) {
        return
      }
      setWidth((current) => (current === null ? current : clampToAvailable(current)))
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [clampToAvailable, isLeftRail])

  const resize = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!isLeftRail) {
      return
    }
    const nav = navRef.current
    if (!nav) {
      return
    }
    disposeDragRef.current?.()
    event.preventDefault()
    const startX = event.clientX
    const startWidth = nav.getBoundingClientRect().width
    let moved = false
    let next = Math.round(startWidth)
    const onMove = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX
      if (!moved && Math.abs(delta) < 4) {
        return
      }
      moved = true
      next = clampToAvailable(startWidth + delta)
      setDragWidth(next)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      disposeDragRef.current = null
      setDragWidth(null)
      if (moved) {
        setWidth(next)
      }
    }
    disposeDragRef.current = onUp
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  const nudge = (delta: number) => {
    const currentWidth = navRef.current?.getBoundingClientRect().width ?? NAV_DEFAULT_WIDTH
    setWidth(clampToAvailable(currentWidth + delta))
  }

  const appliedWidth = isLeftRail ? (dragWidth ?? width) : null
  const style =
    appliedWidth === null
      ? undefined
      : ({ '--nav-width': `${appliedWidth}px` } as CSSProperties)

  const modeLabel =
    mode === null ? '模式切换' : mode === 'immersive' ? '切至创作' : '切至沉浸'
  const modeDisabled =
    worldId === null ||
    mode === null ||
    busy ||
    modeMutation.isPending ||
    pending !== null
  const modeTitle =
    worldId === null
      ? '仅在世界页可用'
      : pending !== null
        ? '请先批准或拒绝待批准的变更集'
        : mode === 'immersive'
          ? '切换到创作模式'
          : '切换到沉浸模式'

  return (
    <nav
      className="app-nav"
      data-slot="nav"
      aria-label="主导航"
      ref={navRef}
      style={style}
    >
      <div className="app-nav-scroll">
        <Link to="/" className="app-nav-brand" title="OriginTheater 世界列表">
          <span className="app-nav-icon" aria-hidden="true">
            <BrandIcon />
          </span>
          <span className="app-nav-label">OriginTheater</span>
        </Link>

        <div className="app-nav-items">
          <NavLink to="/" end title="世界列表" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <WorldsIcon />
            </span>
            <span className="app-nav-label">世界列表</span>
          </NavLink>
          {worldId !== null && (
            <NavLink
              to={`/worlds/${worldId}/state`}
              end
              aria-label={
                manualChangesCount > 0
                  ? `世界状态（${manualChangesCount} 处未提交修改）`
                  : '世界状态'
              }
              title={
                manualChangesCount > 0
                  ? `世界状态（${manualChangesCount} 处未提交修改）`
                  : '世界状态'
              }
              className={navItemClassName}
            >
              <span className="app-nav-icon" aria-hidden="true">
                <StateIcon />
              </span>
              <span className="app-nav-label">世界状态</span>
              {manualChangesCount > 0 && (
                <span className="badge app-nav-badge">{manualChangesCount}</span>
              )}
            </NavLink>
          )}
          {worldId !== null && (
            <NavLink
              to={`/worlds/${worldId}/history`}
              end
              title="世界历史"
              className={navItemClassName}
            >
              <span className="app-nav-icon" aria-hidden="true">
                <HistoryIcon />
              </span>
              <span className="app-nav-label">世界历史</span>
            </NavLink>
          )}
          <span className="app-nav-divider" aria-hidden="true" />
          <NavLink to="/settings/models" title="模型设置" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <ModelsIcon />
            </span>
            <span className="app-nav-label">模型设置</span>
          </NavLink>
          <NavLink to="/settings/prompts" title="提示词" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <PromptsIcon />
            </span>
            <span className="app-nav-label">提示词</span>
          </NavLink>
          <NavLink to="/settings/plugins" title="插件" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <PluginsIcon />
            </span>
            <span className="app-nav-label">插件</span>
          </NavLink>
          <NavLink to="/settings/appearance" title="外观" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <PaletteIcon />
            </span>
            <span className="app-nav-label">外观</span>
          </NavLink>
          <NavLink to="/settings/updates" title="版本更新" className={navItemClassName}>
            <span className="app-nav-icon" aria-hidden="true">
              <RefreshIcon />
            </span>
            <span className="app-nav-label">版本更新</span>
          </NavLink>
        </div>

        <div className="app-nav-footer">
          {worldId !== null && (
            <button
              type="button"
              className="app-nav-item app-nav-mode"
              disabled={modeDisabled}
              title={modeTitle}
              onClick={() => modeMutation.mutate(mode === 'creative' ? 'immersive' : 'creative')}
            >
              <span className="app-nav-icon" aria-hidden="true">
                <ModeIcon />
              </span>
              <span className="app-nav-label">{modeLabel}</span>
            </button>
          )}
          <ErrorAlert error={modeMutation.error} />
        </div>
      </div>

      {isLeftRail && (
        <div
          className="app-nav-resizer"
          data-slot="nav-resizer"
          role="separator"
          aria-orientation="vertical"
          aria-label="调整边栏宽度"
          tabIndex={0}
          onPointerDown={resize}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') {
              return
            }
            event.preventDefault()
            nudge(event.key === 'ArrowLeft' ? -16 : 16)
          }}
        />
      )}
    </nav>
  )
}
