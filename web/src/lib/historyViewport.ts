export type Viewport = { scale: number; pan: { x: number; y: number } }
export type ViewportSize = { width: number; height: number }
export type ViewportMetrics = { columnWidth: number; rowHeight: number; margin: number }

export function resetViewport(
  target: { depth: number; col: number },
  size: ViewportSize,
  metrics: ViewportMetrics,
): Viewport {
  const x = target.col * metrics.columnWidth
  const y = metrics.margin + target.depth * metrics.rowHeight + metrics.rowHeight / 2
  return {
    scale: 1,
    pan: { x: size.width / 2 - x, y: size.height / 2 - y },
  }
}

export function zoomViewport(
  viewport: Viewport,
  factor: number,
  center: { x: number; y: number },
  minScale: number,
  maxScale: number,
): Viewport {
  const scale = Math.min(maxScale, Math.max(minScale, viewport.scale * factor))
  return {
    scale,
    pan: {
      x: center.x - ((center.x - viewport.pan.x) / viewport.scale) * scale,
      y: center.y - ((center.y - viewport.pan.y) / viewport.scale) * scale,
    },
  }
}
