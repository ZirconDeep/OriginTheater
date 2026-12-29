import assert from 'node:assert/strict'
import test from 'node:test'

import type { ChangeSetFilePayload } from '../api/client'
import { displayedFileContent, isConceptPath } from './changeSetDisplay.ts'

test('concept view uses validated operation paths, not directory conventions', () => {
  assert.equal(isConceptPath('people/hero.md'), true)
  assert.equal(isConceptPath('characters/hero.md'), true)
  assert.equal(isConceptPath('index.md'), false)
  assert.equal(isConceptPath('characters/index.md'), false)
  assert.equal(isConceptPath('characters/my_index.md'), true)
  assert.equal(isConceptPath('INDEX.MD'), true)
  assert.equal(isConceptPath('plot/round-01/narrative.md'), false)
  assert.equal(isConceptPath('PLOT/round-01/other.md'), true)
  assert.equal(isConceptPath('notes.txt'), true)
  assert.equal(isConceptPath('characters/hero.yaml'), true)
  assert.equal(isConceptPath('world.json'), false)
})

test('delete views show the removed content instead of an empty after block', () => {
  const file: ChangeSetFilePayload = {
    path: 'lore/old.md',
    op: 'delete',
    before: '旧设定',
    after: '',
  }

  assert.equal(displayedFileContent(file), '旧设定')
})
