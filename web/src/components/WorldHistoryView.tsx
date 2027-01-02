import { useMutation, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { Link } from 'react-router-dom'
import { api, historyErrorMessage, queryKeys, type GitHistoryNode } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { useAfterHistoryChange } from '../hooks/useHistoryChange'
import { useHistoryGate } from '../hooks/useHistoryGate'
import {
  buildEdges,
  buildTree,
  columnX,
  historyNodeLabel,
  layoutTree,
  lineColor,
  lineLanesByNode,
  lineOrder,
  nodesOnLine,
  tipLineNamesOf,
} from '../lib/historyTree'
import { resetViewport, zoomViewport, type Viewport } from '../lib/historyViewport'
import { formatTime } from '../lib/format'
import { ErrorAlert } from './ErrorAlert'
import { HistoryActions } from './HistoryActions'
import { BackIcon, CloseIcon, CrosshairIcon, MinusIcon, PlusIcon, TrashIcon } from './icons'
import { CleanupDialog } from './HistoryCleanupDialog'



/** Canvas units: one generation row and one sibling column. */
const ROW = 56
const COLUMN = 132
const MARGIN = 48
const MIN_SCALE = 0.5
const MAX_SCALE = 1.6
const SCALE_STEP = 1.1



/**
 * Generation-tree history: y is the generation from the root (siblings share a
 * row), x is the centered-subtree column; the tree grows top-down so the root
 * sits at the top and history flows downward with the conversation. Details
 * live in a popover per node; pan by drag, zoom by wheel or the toolbar
 * buttons.
 */

/** The y center of a row: depth 0 (the root) is the topmost row. */
function rowY(depth: number): number {
  return MARGIN + depth * ROW + ROW / 2
}
export function WorldHistoryView({ worldId }: { worldId: string }) {
  const nextSignal = useUnmountAbortSignal()
  const historyChange = useAfterHistoryChange(worldId)
  const gate = useHistoryGate(worldId, true)
  const [cleanupOpen, setCleanupOpen] = useState(false)
  const [selected, setSelected] = useState<string | null>(null)

  // View transform: scale around the container center; translate pans.
  const viewportRef = useRef<HTMLDivElement>(null)
  const [viewportSize, setViewportSize] = useState({ width: 0, height: 0 })
  const [viewport, setViewport] = useState<Viewport>({ scale: 1, pan: { x: 0, y: 0 } })
  const { scale, pan } = viewport
  const panState = useRef<{ startX: number; startY: number; baseX: number; baseY: number } | null>(
    null,
  )

  const historyQuery = useQuery({
    queryKey: queryKeys.history(worldId),
    queryFn: ({ signal }) => api.history(worldId, signal),
  })

  const switchMutation = useMutation({
    mutationFn: (line: string) => api.switchLine(worldId, line, nextSignal()),
    onSuccess: historyChange,
  })

  const layout = useMemo(() => {
    const data = historyQuery.data
    if (data === undefined) {
      return null
    }
    const tree = buildTree(data.nodes)
    const placed = layoutTree(tree)
    const depthBySha = new Map<string, number>()
    for (const item of placed.nodes) {
      depthBySha.set(item.node.sha, item.depth)
    }
    const lineIndexes = lineOrder(data.lines, data.current_line, depthBySha)
    const edges = buildEdges(placed.nodes)
    const currentTip =
      (data.lines.find((line) => line.current) ??
        data.lines.find((line) => line.name === data.current_line))?.tip
    return {
      ...placed,
      lineIndexes,
      edges,
      onCurrentLine: nodesOnLine(data.nodes, currentTip),
      nodeLanes: lineLanesByNode(data.nodes, data.lines, lineIndexes),
    }
  }, [historyQuery.data])

  // The popover needs viewport coordinates; track the size instead of reading
  // the ref during render. Re-run when the canvas first appears after loading.
  useEffect(() => {
    const viewportEl = viewportRef.current
    if (viewportEl === null) {
      return
    }
    const measure = () =>
      setViewportSize({ width: viewportEl.clientWidth, height: viewportEl.clientHeight })
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(viewportEl)
    return () => observer.disconnect()
  }, [layout])

  // Keep centered on the current tip until the user manually pans or zooms,
  // so theme/nav layout switches or window resizes re-center cleanly.
  const userInteracted = useRef(false)
  const lastWorldRef = useRef(worldId)

  useEffect(() => {
    if (lastWorldRef.current !== worldId) {
      lastWorldRef.current = worldId
      userInteracted.current = false
      setSelected(null)
      setCleanupOpen(false)
    }
  }, [worldId])

  useEffect(() => {
    if (layout === null || viewportRef.current === null || userInteracted.current) {
      return
    }
    const data = historyQuery.data
    const tip =
      (data?.lines.find((line) => line.current) ??
        data?.lines.find((line) => line.name === data.current_line))?.tip ?? null
    if (tip === null) {
      return
    }
    const item = layout.nodes.find((entry) => entry.node.sha === tip)
    const viewportEl = viewportRef.current
    if (
      item === undefined ||
      viewportEl === null ||
      viewportEl.clientWidth === 0 ||
      viewportEl.clientHeight === 0
    ) {
      return
    }
    const next = resetViewport(
      { depth: item.depth, col: item.col },
      { width: viewportEl.clientWidth, height: viewportEl.clientHeight },
      { columnWidth: COLUMN, rowHeight: ROW, margin: MARGIN },
    )
    setViewport(next)
  }, [layout, historyQuery.data, viewportSize, worldId])

  const zoomBy = useCallback((factor: number) => {
    const element = viewportRef.current
    if (element === null) {
      return
    }
    userInteracted.current = true
    const center = { x: element.clientWidth / 2, y: element.clientHeight / 2 }
    setViewport((current) => zoomViewport(current, factor, center, MIN_SCALE, MAX_SCALE))
  }, [])

  useEffect(() => {
    const element = viewportRef.current
    if (element === null) {
      return
    }
    const onWheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) {
        return
      }
      event.preventDefault()
      zoomBy(event.deltaY < 0 ? SCALE_STEP : 1 / SCALE_STEP)
    }
    element.addEventListener('wheel', onWheel, { passive: false })
    return () => element.removeEventListener('wheel', onWheel)
  }, [layout, zoomBy])

  const resetToCurrent = () => {
    const viewportEl = viewportRef.current
    const data = historyQuery.data
    const tip =
      (data?.lines.find((line) => line.current) ??
        data?.lines.find((line) => line.name === data.current_line))?.tip ?? null
    const item = tip === null ? undefined : layout?.nodes.find((entry) => entry.node.sha === tip)
    if (viewportEl === null || item === undefined) {
      return
    }
    userInteracted.current = false
    const next = resetViewport(
      { depth: item.depth, col: item.col },
      { width: viewportEl.clientWidth, height: viewportEl.clientHeight },
      { columnWidth: COLUMN, rowHeight: ROW, margin: MARGIN },
    )
    setViewport(next)
  }

  const disposePanRef = useRef<(() => void) | null>(null)
  useEffect(() => () => disposePanRef.current?.(), [])

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    disposePanRef.current?.()
    // Dragging the background pans; node clicks stop propagation.
    panState.current = {
      startX: event.clientX,
      startY: event.clientY,
      baseX: viewport.pan.x,
      baseY: viewport.pan.y,
    }
    const onMove = (moveEvent: PointerEvent) => {
      const state = panState.current
      if (state === null) {
        return
      }
      userInteracted.current = true
      setViewport((current) => ({
        ...current,
        pan: {
          x: state.baseX + (moveEvent.clientX - state.startX),
          y: state.baseY + (moveEvent.clientY - state.startY),
        },
      }))
    }
    const onUp = () => {
      panState.current = null
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      disposePanRef.current = null
    }
    disposePanRef.current = onUp
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  const closePopover = () => setSelected(null)

  if (historyQuery.isPending) {
    return (
      <p className="meta" role="status">
        正在读取世界历史…
      </p>
    )
  }
  if (historyQuery.error !== null) {
    return <ErrorAlert error={historyQuery.error} prefix="无法读取世界历史：" />
  }

  const data = historyQuery.data
  if (data === undefined) {
    return null
  }
  const current =
    data.lines.find((line) => line.current) ??
    data.lines.find((line) => line.name === data.current_line) ??
    null
  const currentName = current?.name ?? data.current_line
  const currentTip = current?.tip ?? null
  const switchBlocked = gate.blockedReason !== null

  const width = MARGIN * 2 + layout!.maxCol * COLUMN + COLUMN
  const height = MARGIN * 2 + layout!.maxDepth * ROW + ROW

  return (
    <div className="history-view" data-slot="history-view">
      <div className="history-toolbar">
        <div className="history-title">
          <h1>世界历史</h1>
          <span className="meta">当前线路：{currentName}</span>
        </div>
        <div className="history-legend" aria-label="线路图例">
          {data.lines.map((line) => {
            const active = line.name === currentName
            const index = layout?.lineIndexes.get(line.name) ?? 0
            return (
              <button
                key={line.name}
                type="button"
                className={active ? 'history-line-chip active' : 'history-line-chip'}
                disabled={switchBlocked || active}
                title={
                  switchBlocked
                    ? (gate.blockedReason ?? '暂不可切换线路')
                    : active
                      ? '这已是当前线路'
                      : `切换到线路「${line.name}」`
                }
                onClick={() => switchMutation.mutate(line.name)}
              >
                <span className="history-line-swatch" style={{ background: lineColor(index) }} />
                {line.name}
              </button>
            )
          })}
        </div>
        <div className="actions history-toolbar-actions">
          <button
            type="button"
            className="icon-button"
            aria-label="缩小"
            title="缩小"
            disabled={scale <= MIN_SCALE}
            onClick={() => zoomBy(1 / SCALE_STEP)}
          >
            <MinusIcon />
          </button>
          <span className="meta history-zoom-level">{Math.round(scale * 100)}%</span>
          <button
            type="button"
            className="icon-button"
            aria-label="放大"
            title="放大"
            disabled={scale >= MAX_SCALE}
            onClick={() => zoomBy(SCALE_STEP)}
          >
            <PlusIcon />
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="重置视图"
            title="重置缩放并回到当前节点"
            onClick={resetToCurrent}
          >
            <CrosshairIcon />
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="清理历史"
            title="预览并清理不可达的节点"
            onClick={() => setCleanupOpen(true)}
          >
            <TrashIcon />
          </button>
          <Link
            className="button icon-button"
            to={`/worlds/${worldId}`}
            aria-label="返回剧情"
            title="返回剧情"
          >
            <BackIcon />
          </Link>
        </div>
      </div>

      {switchMutation.error !== null && (
        <p className="error" role="alert">
          切换线路失败：{historyErrorMessage(switchMutation.error)}
        </p>
      )}

      {layout !== null && layout.nodes.length > 0 ? (
        <div
          className="history-canvas"
          ref={viewportRef}
          onPointerDown={onPointerDown}
        >
          <div
            className="history-canvas-inner"
            style={{
              width,
              height,
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${scale})`,
            }}
          >
            <svg className="history-edges" width={width} height={height} aria-hidden="true">
              {layout.edges.map((edge) => {
                const color = lineColor(layout.nodeLanes.get(edge.child.sha) ?? 0)
                const x1 = columnX(edge.parentCol, COLUMN)
                const y1 = rowY(edge.parentDepth)
                const x2 = columnX(edge.childCol, COLUMN)
                const y2 = rowY(edge.childDepth)
                const midY = (y1 + y2) / 2
                const path =
                  x1 === x2
                    ? `M ${x1} ${y1} L ${x2} ${y2}`
                    : `M ${x1} ${y1} C ${x1} ${midY}, ${x2} ${midY}, ${x2} ${y2}`
                return (
                  <path
                    key={`${edge.parent.sha}-${edge.child.sha}`}
                    d={path}
                    fill="none"
                    stroke={color}
                    strokeWidth={2}
                    strokeLinecap="round"
                  />
                )
              })}
            </svg>

            {layout.nodes.map(({ node, depth, col }) => {
              const color = lineColor(layout.nodeLanes.get(node.sha) ?? 0)
              const isCurrentTip = node.sha === currentTip
              return (
                <button
                  type="button"
                  key={node.sha}
                  className={
                    'history-tree-node' +
                    (isCurrentTip ? ' cur' : '') +
                    (selected === node.sha ? ' sel' : '')
                  }
                  style={{
                    left: columnX(col, COLUMN),
                    top: rowY(depth),
                  }}
                  title={`${node.subject} · ${formatTime(node.at)}`}
                  onClick={(event) => {
                    event.stopPropagation()
                    setSelected((current) => (current === node.sha ? null : node.sha))
                  }}
                >
                  <span className="dot" style={{ background: color }} />
                  <span className="lbl">{historyNodeLabel(node)}</span>
                </button>
              )
            })}
          </div>

          {selected !== null &&
            layout.nodes.some((entry) => entry.node.sha === selected) &&
            (() => {
              const entry = layout.nodes.find((item) => item.node.sha === selected) as {
                node: GitHistoryNode
                depth: number
                col: number
              }
              const node = entry.node
              const rollbackReason =
                node.sha === currentTip
                  ? '已是当前节点'
                  : !layout.onCurrentLine.has(node.sha)
                    ? '不在当前线路'
                    : null
              return (
                <div
                  className="history-popover"
                  role="dialog"
                  aria-label={`节点详情 ${historyNodeLabel(node)}`}
                  style={popoverStyle(entry, {
                    scale,
                    pan,
                    viewportWidth: viewportSize.width,
                    viewportHeight: viewportSize.height,
                  })}
                  onPointerDown={(event) => event.stopPropagation()}
                >
                  <button
                    type="button"
                    className="icon-button history-popover-close"
                    aria-label="关闭详情"
                    title="关闭详情"
                    onClick={closePopover}
                  >
                    <CloseIcon />
                  </button>
                  <h2>{historyNodeLabel(node)}</h2>
                  <p className="meta">
                    {formatTime(node.at)} · <code>{node.short}</code>
                  </p>
                  <p className="meta">
                    线路末端：{tipLineNamesOf(node, data.lines).join('、') || '—'}
                  </p>
                  <HistoryActions
                    key={node.sha}
                    worldId={worldId}
                    nodeSha={node.sha}
                    reason={gate.blockedReason}
                    rollbackReason={rollbackReason}
                  />
                </div>
              )
            })()}
        </div>
      ) : (
        <p className="meta">还没有历史节点。</p>
      )}

      {cleanupOpen && (
        <CleanupDialog
          worldId={worldId}
          reason={gate.blockedReason}
          onClose={() => setCleanupOpen(false)}
        />
      )}
    </div>
  )
}

/* ---------- helpers (kept local to the view) ---------- */

function popoverStyle(
  entry: { node: GitHistoryNode; depth: number; col: number },
  view: {
    scale: number
    pan: { x: number; y: number }
    viewportWidth: number
    viewportHeight: number
  },
): { left: number; top: number } {
  const x = columnX(entry.col, COLUMN) * view.scale + view.pan.x
  const y = rowY(entry.depth) * view.scale + view.pan.y
  const vw = view.viewportWidth
  const vh = view.viewportHeight
  const POPOVER_W = 296
  const POPOVER_H = 220
  let left = x + 18
  if (left + POPOVER_W > vw - 8) {
    left = Math.max(8, x - POPOVER_W - 18)
  }
  let top = y - 12
  top = Math.min(Math.max(8, top), Math.max(8, vh - POPOVER_H - 8))
  return { left, top }
}
