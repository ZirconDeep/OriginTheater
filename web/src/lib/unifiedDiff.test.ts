import assert from 'node:assert/strict'
import { test } from 'node:test'

import { parseUnifiedDiff } from './unifiedDiff.ts'

test('empty diff returns no lines', () => {
  assert.deepEqual(parseUnifiedDiff(''), [])
})

test('classifies meta headers, hunks, additions, deletions, and context', () => {
  const sample = [
    '--- a/lore/town.md',
    '+++ b/lore/town.md',
    '@@ -1,3 +1,3 @@',
    ' unchanged',
    '-old line',
    '+new line',
  ].join('\n')

  assert.deepEqual(parseUnifiedDiff(sample), [
    { kind: 'meta', text: '--- a/lore/town.md' },
    { kind: 'meta', text: '+++ b/lore/town.md' },
    { kind: 'hunk', text: '@@ -1,3 +1,3 @@' },
    { kind: 'ctx', text: ' unchanged' },
    { kind: 'del', text: '-old line' },
    { kind: 'add', text: '+new line' },
  ])
})

test('normalizes CRLF line endings', () => {
  const lines = parseUnifiedDiff('--- a/a.md\r\n+++ b/a.md\r\n+hello')
  assert.deepEqual(lines.map((item) => item.kind), ['meta', 'meta', 'add'])
})

test('does not classify --- or +++ lines inside a hunk as meta headers', () => {
  const sample = [
    '--- a/note.md',
    '+++ b/note.md',
    '@@ -1,2 +1,2 @@',
    '--- old ruler',
    '+++ new prefix',
  ].join('\n')

  assert.deepEqual(parseUnifiedDiff(sample), [
    { kind: 'meta', text: '--- a/note.md' },
    { kind: 'meta', text: '+++ b/note.md' },
    { kind: 'hunk', text: '@@ -1,2 +1,2 @@' },
    { kind: 'del', text: '--- old ruler' },
    { kind: 'add', text: '+++ new prefix' },
  ])
})
