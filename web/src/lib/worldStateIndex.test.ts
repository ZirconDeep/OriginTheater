import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { TreeConcept } from '../api/client'
import { buildWorldStateIndex } from './worldStateIndex.ts'

function concept(
  path: string,
  extra: Partial<TreeConcept> = {},
): TreeConcept {
  return {
    path,
    type: 'Lore',
    title: path,
    description: '',
    raw: '',
    entity: null,
    invalid: false,
    ...extra,
  }
}

test('character entities ignore invalid concepts and sort their members', () => {
  const index = buildWorldStateIndex([
    concept('characters/z.md', { entity: 'hero', type: 'Character', title: '英雄' }),
    concept('lore/a.md', { entity: 'hero', title: '佩剑' }),
    concept('characters/broken.md', { entity: 'hero', type: 'Character', invalid: true }),
    concept('lore/not-character.md', { entity: 'group', title: '设定' }),
  ])

  assert.deepEqual(
    index.characters.map((item) => item.id),
    ['hero'],
  )
  assert.deepEqual(
    index.characters[0].members.map((item) => item.path),
    ['characters/z.md', 'lore/a.md'],
  )
})

test('yaml characters are listed while plain text and non-text files stay in the tree', () => {
  const index = buildWorldStateIndex([
    concept('characters/role_a.yaml', {
      entity: 'characters/role_a.yaml',
      type: 'Character',
      title: '角色甲',
      raw: 'type: Character\ntitle: 角色甲\n',
    }),
    concept('notes.txt', {
      type: null,
      title: null,
      entity: null,
      raw: '笔记',
    }),
    concept('assets/cover.png', {
      type: null,
      title: null,
      entity: null,
      raw: null,
    }),
  ])

  assert.deepEqual(
    index.characters.map((item) => [item.id, item.title]),
    [['characters/role_a.yaml', '角色甲']],
  )
  assert.deepEqual(
    index.tree.map((node) => (node.type === 'dir' ? node.path : node.concept.path)),
    ['characters', 'assets', 'notes.txt'],
  )
})

test('the directory tree skips index and duplicate paths and sorts folders first', () => {
  const index = buildWorldStateIndex([
    concept('characters/hero.md'),
    concept('characters/index.md', { type: 'Index', title: null, entity: null }),
    concept('characters/hero.md', { title: 'duplicate' }),
    concept('index.md'),
    concept('lore/events/dawn.md'),
  ])

  assert.deepEqual(index.characters, [])
  assert.deepEqual(
    index.tree.map((node) => (node.type === 'dir' ? node.path : node.concept.path)),
    ['characters', 'lore'],
  )
  const characters = index.tree[0]
  assert.ok(characters.type === 'dir')
  if (characters.type === 'dir') {
    assert.deepEqual(
      characters.children.map((node) => (node.type === 'dir' ? node.path : node.concept.path)),
      ['characters/index.md', 'characters/hero.md'],
    )
  }
  const lore = index.tree[1]
  assert.ok(lore.type === 'dir')
  if (lore.type === 'dir') {
    assert.deepEqual(
      lore.children.map((node) => (node.type === 'dir' ? node.path : node.concept.path)),
      ['lore/events'],
    )
  }
})
