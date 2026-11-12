import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { DirectorEvent } from '../api/client'
import { isLiveTextCovered, isLiveToolCovered } from './liveOverlay.ts'

function event(name: string, overrides: Partial<DirectorEvent> = {}): DirectorEvent {
  return {
    event: name,
    event_id: `${name}-id`,
    interaction_id: 'i-1',
    at: null,
    round: 1,
    interaction_no: null,
    step: null,
    node: null,
    channel: null,
    kind: null,
    text: null,
    in_reply_to: null,
    ...overrides,
  }
}

const live = { interaction_id: 'i-1', step: 2 }

test('live text stays visible until a non-user event of the interaction reaches its step', () => {
  assert.equal(isLiveTextCovered(live, []), false)
  assert.equal(isLiveTextCovered(live, [event('user', { step: 2 })]), false)
  assert.equal(isLiveTextCovered(live, [event('model_reply', { step: 1 })]), false)
  assert.equal(isLiveTextCovered(live, [event('model_reply', { step: 2 })]), true)
  assert.equal(isLiveTextCovered(live, [event('tool_call', { step: 5 })]), true)
})

test('a terminal event hides the live text whatever its step', () => {
  for (const name of ['assistant', 'failed', 'rejected']) {
    assert.equal(isLiveTextCovered(live, [event(name, { step: null })]), true, name)
  }
})

test('another interaction never hides the live text', () => {
  assert.equal(
    isLiveTextCovered(live, [event('assistant', { interaction_id: 'i-2', step: 2 })]),
    false,
  )
})

test('a persisted tool call hides only the live line with the same step and call id', () => {
  const tool = { step: 2, call_id: 'call_0' }
  const call = (step: number | null, callId: string | null, interaction = 'i-1') =>
    event('tool_call', {
      interaction_id: interaction,
      step,
      tool: { call_id: callId, name: 'read', path: 'index.md' },
    })

  assert.equal(isLiveToolCovered(live, tool, []), false)
  assert.equal(isLiveToolCovered(live, tool, [call(2, 'call_0')]), true)
  assert.equal(isLiveToolCovered(live, tool, [call(1, 'call_0')]), false)
  assert.equal(isLiveToolCovered(live, tool, [call(2, 'call_1')]), false)
  assert.equal(isLiveToolCovered(live, tool, [call(2, 'call_0', 'i-2')]), false)
  assert.equal(
    isLiveToolCovered(live, tool, [event('tool_result', { step: 2, tool: { call_id: 'call_0' } })]),
    false,
  )
})
