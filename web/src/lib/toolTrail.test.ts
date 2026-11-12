import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { DirectorEvent } from '../api/client'
import {
  interactionBlocks,
  interactionNo,
  toolCallKey,
  toolLineLabel,
  toolLineSummary,
  toolResults,
} from './toolTrail.ts'

/** Only the fields a case needs; the helpers never touch the rest. */
const event = (partial: Partial<DirectorEvent>): DirectorEvent => partial as DirectorEvent
const tool = (callId: string | null): DirectorEvent['tool'] =>
  ({ call_id: callId }) as DirectorEvent['tool']

test('a round splits into one block per interaction, keeping the log order', () => {
  const blocks = interactionBlocks([
    event({ event: 'user', interaction_id: 'a', event_id: '1' }),
    event({ event: 'tool_call', interaction_id: 'a', event_id: '2' }),
    event({ event: 'tool_result', interaction_id: 'a', event_id: '3' }),
    event({ event: 'user', interaction_id: 'b', event_id: '4' }),
    event({ event: 'tool_call', interaction_id: 'b', event_id: '5' }),
  ])

  assert.deepEqual(
    blocks.map((block) => [block.interactionId, block.entries.map((item) => item.event_id)]),
    [
      ['a', ['1', '2', '3']],
      ['b', ['4', '5']],
    ],
  )
})

test('a block ordinal comes from its stored user event, never its position', () => {
  const blocks = interactionBlocks([
    event({ event: 'user', interaction_id: 'a', event_id: '1', interaction_no: 3 }),
    event({ event: 'assistant', interaction_id: 'a', event_id: '2' }),
    event({ event: 'user', interaction_id: 'b', event_id: '3' }),
  ])

  assert.equal(interactionNo(blocks[0].entries), 3)
  assert.equal(interactionNo(blocks[1].entries), null)
})

test('interleaved interactions are merged by id, not by position', () => {
  const blocks = interactionBlocks([
    event({ event: 'user', interaction_id: 'a', event_id: '1' }),
    event({ event: 'user', interaction_id: 'b', event_id: '2' }),
    event({ event: 'tool_call', interaction_id: 'a', event_id: '3' }),
  ])

  assert.deepEqual(
    blocks.map((block) => [block.interactionId, block.entries.map((item) => item.event_id)]),
    [
      ['a', ['1', '3']],
      ['b', ['2']],
    ],
  )
})

test('a tool result pairs with its call inside the interaction', () => {
  const call = event({ event: 'tool_call', event_id: 'c1', interaction_id: 'a', tool: tool('k1') })
  const result = event({ event: 'tool_result', event_id: 'r1', interaction_id: 'a', tool: tool('k1') })
  const bare = event({ event: 'tool_call', event_id: 'c2', interaction_id: 'a' })

  const paired = toolResults([call, result, bare])

  assert.equal(paired.get(toolCallKey(call)), result)
  assert.equal(toolCallKey(bare), '\u0000c2')
})

test('call ids that repeat across steps stay paired with their own step', () => {
  // Providers issue ids per reply, so `call_0` legitimately comes back.
  const first = event({ event: 'tool_call', event_id: 'c1', interaction_id: 'a', step: 0, tool: tool('call_0') })
  const firstResult = event({ event: 'tool_result', event_id: 'r1', interaction_id: 'a', step: 0, tool: tool('call_0') })
  const second = event({ event: 'tool_call', event_id: 'c2', interaction_id: 'a', step: 1, tool: tool('call_0') })
  const secondResult = event({ event: 'tool_result', event_id: 'r2', interaction_id: 'a', step: 1, tool: tool('call_0') })

  const paired = toolResults([first, firstResult, second, secondResult])

  assert.equal(paired.get(toolCallKey(first)), firstResult)
  assert.equal(paired.get(toolCallKey(second)), secondResult)
  assert.notEqual(toolCallKey(first), toolCallKey(second))
})

test('the tool line label is the name plus the path', () => {
  assert.equal(toolLineLabel('read', 'characters/k.md'), 'read characters/k.md')
  assert.equal(toolLineLabel('list', null), 'list')
  assert.equal(toolLineLabel(null, undefined), '工具')
})

test('a summary that repeats the label keeps only its effect', () => {
  assert.equal(toolLineSummary('write characters/k.md', 'write characters/k.md create'), 'create')
  assert.equal(
    toolLineSummary('read characters/k.md', 'read characters/k.md (12 chars)'),
    '(12 chars)',
  )
  assert.equal(
    toolLineSummary('read characters/k.md', 'read characters/k.md: file does not exist'),
    'file does not exist',
  )
  assert.equal(toolLineSummary('read characters/k.md', 'read characters/k.md'), null)
})

test('a summary that does not repeat the label is kept as is', () => {
  assert.equal(toolLineSummary('list characters/', '4 entries'), '4 entries')
  assert.equal(toolLineSummary('read x.md', null), null)
})

test('a tool without a path is labelled with its arguments instead', () => {
  assert.equal(toolLineLabel('fake__echo', null, '{"text": "你好"}'), 'fake__echo {"text": "你好"}')
  assert.equal(toolLineLabel('fake__echo', null, null), 'fake__echo')
  // A path still wins: the arguments are not shown next to it.
  assert.equal(
    toolLineLabel('read', 'characters/k.md', '{"path": "characters/k.md"}'),
    'read characters/k.md',
  )
})

test('a summary that repeats only the tool name keeps only its effect', () => {
  assert.equal(toolLineSummary('fake__echo {"text": "你好"}', 'fake__echo (12 chars)'), '(12 chars)')
  assert.equal(
    toolLineSummary('fake__echo {"text": "你好"}', 'fake__echo: 音色列表为空'),
    '音色列表为空',
  )
  // A summary that says something of its own stays as it is.
  assert.equal(toolLineSummary('fake__echo {"text": "你好"}', '另外给作者的说明'), '另外给作者的说明')
})
