import assert from 'node:assert/strict'
import test from 'node:test'

import { validateLineName } from './branchName.ts'

test('valid line names pass', () => {
  assert.equal(validateLineName('main'), null)
  assert.equal(validateLineName('story/alternate'), null)
  assert.equal(validateLineName('story/conversation.txt'), null)
})

test('Windows reserved device names are rejected in every path component', () => {
  for (const name of ['NUL', 'con.txt', 'COM1', 'lpt9.md', 'story/AUX', 'PRN.log']) {
    assert.match(validateLineName(name) ?? '', /保留设备名/, name)
  }
})

test('the existing Git-ref rules still apply', () => {
  assert.match(validateLineName('') ?? '', /1–64/)
  assert.match(validateLineName('bad name') ?? '', /不合法字符/)
  assert.match(validateLineName('../escape') ?? '', /不能以/)
  assert.match(validateLineName('a//b') ?? '', /不能包含/)
})
