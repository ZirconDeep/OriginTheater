import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { DirectorEvent } from '../api/client'
import { buildDirectorThreadModel } from './directorThread.ts'

function event(
  event_id: string,
  interaction_id: string,
  round: number | null,
  name: DirectorEvent['event'] = 'user',
  interaction_no: number | null = null,
): DirectorEvent {
  return {
    event: name,
    event_id,
    interaction_id,
    at: null,
    round,
    interaction_no,
    step: null,
    node: null,
    channel: null,
    kind: null,
    text: null,
    in_reply_to: null,
  }
}

test('groups keep log order, sort rounds and include a pending change set once', () => {
  const pending = {
    change_set_id: 'pending-1',
    interaction_id: 'i-2',
    round: 2,
    change_kind: 'world' as const,
    text: null,
    warnings: [],
    files: [],
    before_sha256: null,
    step: 1,
    interaction_no: null,
  }
  const items = [
    event('u-2', 'i-2', 2, 'user', 1),
    event('u-1', 'i-1', 1),
    event('u-0', 'i-0', null),
  ]

  const model = buildDirectorThreadModel(items, pending)

  assert.deepEqual(model.groups.map((group) => group.round), [1, 2, null])
  assert.equal(model.groups[1].includePending, true)
  assert.equal(model.latestRound, 2)
  assert.equal(model.latestInteractionNo, 1)
  assert.equal(model.headerLabel, '第2轮 · 第1次交互')
})

test('a pending change set already present in the thread is not appended again', () => {
  const pending = {
    change_set_id: 'cs-1',
    interaction_id: 'i-1',
    round: 1,
    change_kind: 'world' as const,
    text: null,
    warnings: [],
    files: [],
    before_sha256: null,
    step: 1,
    interaction_no: null,
  }
  const items = [
    event('u-1', 'i-1', 1, 'user', 1),
    { ...event('cs-1', 'i-1', 1, 'change_set'), change_set_id: 'cs-1' },
  ]

  const model = buildDirectorThreadModel(items, pending)

  assert.equal(model.groups.length, 1)
  assert.equal(model.groups[0].includePending, false)
  assert.equal(model.latestInteractionNo, 1)
})

test('the header reads the latest interaction ordinal, not an interaction count', () => {
  const items = [
    event('u-1', 'i-1', 2, 'user', 1),
    event('u-2', 'i-2', 2, 'user', 2),
    event('u-3', 'i-3', 2, 'user', 3),
    event('a-3', 'i-3', 2, 'assistant'),
  ]

  const model = buildDirectorThreadModel(items, null)

  assert.equal(model.latestInteractionNo, 3)
  assert.equal(model.headerLabel, '第2轮 · 第3次交互')
})

test('a missing number on the latest interaction is not borrowed from an older one', () => {
  const items = [
    event('u-1', 'i-1', 2, 'user', 1),
    event('u-2', 'i-2', 2, 'user', null),
  ]

  const model = buildDirectorThreadModel(items, null)

  assert.equal(model.latestRound, 2)
  assert.equal(model.latestInteractionNo, null)
  assert.equal(model.headerLabel, '第2轮')
})

test('a pending-only interaction supplies the latest round and ordinal', () => {
  const pending = {
    change_set_id: 'pending-1',
    interaction_id: 'i-2',
    round: 2,
    interaction_no: 3,
    change_kind: 'world' as const,
    text: null,
    warnings: [],
    files: [],
    before_sha256: null,
    step: 1,
  }

  const model = buildDirectorThreadModel([], pending)

  assert.equal(model.latestRound, 2)
  assert.equal(model.latestInteractionNo, 3)
  assert.equal(model.headerLabel, '第2轮 · 第3次交互')
  assert.equal(model.groups[0].includePending, true)
})

test('a trailing manual_edit event keeps the latest interaction ordinal in the header', () => {
  const items = [
    event('u-1', 'i-1', 2, 'user', 2),
    event('a-1', 'i-1', 2, 'assistant'),
    event('m-1', 'i-manual', 2, 'manual_edit'),
  ]

  const model = buildDirectorThreadModel(items, null)

  assert.equal(model.latestRound, 2)
  assert.equal(model.latestInteractionNo, 2)
  assert.equal(model.headerLabel, '第2轮 · 第2次交互')
})

test('a manual_edit-only round leaves the ordinal blank without throwing', () => {
  const items = [event('m-1', 'i-manual', 2, 'manual_edit')]

  const model = buildDirectorThreadModel(items, null)

  assert.equal(model.latestRound, 2)
  assert.equal(model.latestInteractionNo, null)
  assert.equal(model.headerLabel, '第2轮')
})
