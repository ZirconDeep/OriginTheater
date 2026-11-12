import assert from 'node:assert/strict'
import { test } from 'node:test'

import { resetViewport, zoomViewport } from './historyViewport.ts'

const metrics = { columnWidth: 132, rowHeight: 56, margin: 48 }

test('reset centers the target even when scale is already one', () => {
  const viewport = resetViewport(
    { depth: 2, col: 3 },
    { width: 800, height: 600 },
    metrics,
  )
  assert.deepEqual(viewport, {
    scale: 1,
    pan: { x: 4, y: 112 },
  })
})

test('zoom keeps the supplied viewport point anchored and clamps the scale', () => {
  const viewport = zoomViewport(
    { scale: 1, pan: { x: 0, y: 0 } },
    2,
    { x: 100, y: 50 },
    0.5,
    1.6,
  )
  assert.deepEqual(viewport, {
    scale: 1.6,
    pan: { x: -60, y: -30 },
  })
})

test('sequential zoom updates compound instead of reusing one snapshot', () => {
  const first = zoomViewport(
    { scale: 1, pan: { x: 0, y: 0 } },
    1.1,
    { x: 100, y: 50 },
    0.5,
    1.6,
  )
  const second = zoomViewport(first, 1.1, { x: 100, y: 50 }, 0.5, 1.6)
  assert.ok(Math.abs(second.scale - 1.21) < 1e-12)
})
