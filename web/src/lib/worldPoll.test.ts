import assert from 'node:assert/strict'
import { test } from 'node:test'

import { pollChanged } from './worldPoll.ts'

test('a changed revision is a change', () => {
  assert.equal(pollChanged({ rev: 'a', manualSig: 'x' }, { rev: 'b', manualSig: 'x' }), true)
})

test('a changed idle signature is a change', () => {
  assert.equal(pollChanged({ rev: 'a', manualSig: 'x' }, { rev: 'a', manualSig: 'y' }), true)
})

test('a withheld signature with the same revision is not a change', () => {
  assert.equal(pollChanged({ rev: 'a', manualSig: 'x' }, { rev: 'a', manualSig: null }), false)
})

test('the first sample is only remembered', () => {
  assert.equal(pollChanged(null, { rev: 'a', manualSig: 'x' }), false)
})
