import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  historyStatsText,
  previewKey,
  previewRequest,
  type PreviewTarget,
} from './promptPreview.ts'

const stats = {
  history_included: 2,
  history_evicted: 0,
  history_completed: 5,
  history_chars: 1234,
  history_enabled: true,
  history_available: true,
}

test('the full-request preview leaves both include fields null so the input tail is rendered', () => {
  assert.deepEqual(previewRequest({ kind: 'full' }, 'world-1'), {
    world_id: 'world-1',
    include_node: null,
    include_group: null,
  })
  assert.deepEqual(previewRequest({ kind: 'full' }, null), {
    world_id: null,
    include_node: null,
    include_group: null,
  })
})

test('group and node previews still send only their own selector', () => {
  assert.deepEqual(previewRequest({ kind: 'group', group: 'history' }, 'world-1'), {
    world_id: 'world-1',
    include_node: null,
    include_group: 'history',
  })
  assert.deepEqual(previewRequest({ kind: 'node', id: 'node-1' }, 'world-1'), {
    world_id: 'world-1',
    include_node: 'node-1',
    include_group: null,
  })
})

test('preview cache keys distinguish off, full, group and node targets', () => {
  const targets: PreviewTarget[] = [
    { kind: 'off' },
    { kind: 'full' },
    { kind: 'group', group: 'history' },
    { kind: 'node', id: 'node-1' },
  ]
  assert.deepEqual(targets.map(previewKey), ['', '#full', '#group:history', '#node:node-1'])
  assert.equal(new Set(targets.map(previewKey)).size, targets.length)
  assert.notEqual(previewKey({ kind: 'node', id: 'full' }), previewKey({ kind: 'full' }))
  assert.notEqual(
    previewKey({ kind: 'node', id: 'group:history' }),
    previewKey({ kind: 'group', group: 'history' }),
  )
})

test('history stats text reports retained, total, evicted and disabled/unavailable states', () => {
  const text = historyStatsText(stats)
  assert.match(text, /2\/5 条已完成交互/)
  assert.match(text, /1234 字符/)
  assert.doesNotMatch(text, /已移出/)

  const evicted = historyStatsText({ ...stats, history_included: 1, history_evicted: 4 })
  assert.match(evicted, /1\/5 条已完成交互/)
  assert.match(evicted, /已移出最旧 4 条/)

  assert.equal(
    historyStatsText({ ...stats, history_available: false }),
    '本轮历史：未选择世界，无法预览',
  )
  assert.equal(
    historyStatsText({ ...stats, history_enabled: false }),
    '本轮历史：已禁用',
  )
  // No world means no history even if the node is enabled; unavailable wins.
  assert.equal(
    historyStatsText({ ...stats, history_available: false, history_enabled: false }),
    '本轮历史：未选择世界，无法预览',
  )
})
