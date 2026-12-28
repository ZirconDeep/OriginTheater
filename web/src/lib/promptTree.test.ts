import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  ancestorHasBudget,
  ancestorIds,
  applyMove,
  collectSubtreeIds,
  findNode,
  isKnownPromptVariable,
  removeNode,
  type PromptTreeNode,
} from './promptTree.ts'

function leaf(id: string, text = ''): PromptTreeNode {
  return { id, name: id, enabled: true, text, children: [], budget: null }
}

function group(id: string, children: PromptTreeNode[]): PromptTreeNode {
  return { id, name: id, enabled: true, text: null, children, budget: null }
}

/** The library's adjustMoveIndex, mirrored: drop the dragged ids that sit
 * before the target index, because the reported index counts them in place. */
function adjust({ dragIds, index, siblingIds }: { dragIds: string[]; index: number; siblingIds: string[] }): number {
  let adjusted = index
  for (const id of dragIds) {
    const at = siblingIds.indexOf(id)
    if (at !== -1 && at < index) {
      adjusted -= 1
    }
  }
  return adjusted
}

const move = (nodes: PromptTreeNode[], dragIds: string[], parentId: string | null, index: number) =>
  applyMove(adjust, nodes, dragIds, parentId, index)

// -- tests --------------------------------------------------------------------

test('same-parent downward move lands on the reported slot (no overshoot)', () => {
  // [a,b,c]: dragging a below b reports index 2 (a still counted in place);
  // corrected to 1 -> detach a, insert at 1 -> [b,a,c]... wait: [b,a,c] is
  // a below b. Correct.
  const tree = [leaf('a'), leaf('b'), leaf('c')]
  const moved = move(tree, ['a'], null, 2)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['b', 'a', 'c'],
  )
})

test('dragging to the original slot is a no-op order', () => {
  // [a,b,c]: a onto the a|b gap reports index 1; corrected to 0 -> original.
  const tree = [leaf('a'), leaf('b'), leaf('c')]
  const moved = move(tree, ['a'], null, 1)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['a', 'b', 'c'],
  )
})

test('applyMove reorders within the same level (upward)', () => {
  const tree = [leaf('a'), leaf('b'), group('g', [leaf('x'), leaf('y')])]
  const moved = move(tree, ['g'], null, 0)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['g', 'a', 'b'],
  )
  assert.deepEqual(
    moved[0].children.map((n) => n.id),
    ['x', 'y'],
  )
})

test('applyMove re-parents into a group at an index', () => {
  const tree = [group('g', [leaf('x')]), leaf('b'), leaf('c')]
  const moved = move(tree, ['c'], 'g', 0)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['g', 'b'],
  )
  assert.deepEqual(
    moved[0].children.map((n) => n.id),
    ['c', 'x'],
  )
})

test('applyMove lifts a node out to the root', () => {
  const tree = [leaf('a'), group('g', [leaf('x'), leaf('y')])]
  const moved = move(tree, ['x'], null, 1)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['a', 'x', 'g'],
  )
  assert.deepEqual(
    moved[2].children.map((n) => n.id),
    ['y'],
  )
})

test('applyMove handles a multi-drag of siblings (library index semantics)', () => {
  const tree = [leaf('a'), leaf('b'), leaf('c'), leaf('d')]
  // Dragging a,b to the end reports index 4 (both counted in place);
  // corrected to 2 -> detach, insert at the end of [c,d].
  const moved = move(tree, ['a', 'b'], null, 4)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['c', 'd', 'a', 'b'],
  )
})

test('applyMove into a deep group keeps the rest intact', () => {
  const inner = group('inner', [leaf('deep')])
  const tree = [group('outer', [inner, leaf('side')]), leaf('top')]
  const moved = move(tree, ['top'], 'inner', 1)
  const outer = moved[0]
  assert.deepEqual(
    outer.children.map((n) => n.id),
    ['inner', 'side'],
  )
  assert.deepEqual(
    outer.children[0].children.map((n) => n.id),
    ['deep', 'top'],
  )
})

test('applyMove clamps the index past the end', () => {
  const tree = [leaf('a'), leaf('b')]
  const moved = move(tree, ['a'], null, 99)
  assert.deepEqual(
    moved.map((n) => n.id),
    ['b', 'a'],
  )
})

test('applyMove with unknown ids (cross-tree) is a no-op', () => {
  const tree = [leaf('a'), leaf('b')]
  assert.equal(move(tree, ['zz'], null, 0), tree)
})

test('applyMove into an empty group fills it', () => {
  const tree = [group('g', []), leaf('b')]
  const moved = move(tree, ['b'], 'g', 0)
  assert.deepEqual(
    moved[0].children.map((n) => n.id),
    ['b'],
  )
})

test('removeNode detaches nested nodes', () => {
  const tree = [group('g', [leaf('x'), group('h', [leaf('deep')])]), leaf('top')]
  const pruned = removeNode(tree, 'h')
  assert.deepEqual(
    pruned[0].children.map((n) => n.id),
    ['x'],
  )
  assert.equal(findNode(pruned, 'deep'), null)
})

test('applyMove refuses to drop a node inside a text leaf', () => {
  const tree = [leaf('a'), leaf('b')]
  const moved = move(tree, ['b'], 'a', 0)
  assert.equal(moved, tree)
  assert.equal(moved[0].children.length, 0)
})

test('applyMove allows reordering tool_rules but refuses budgeted ancestors and dropping inside it', () => {
  const rules: PromptTreeNode = {
    id: 'rules',
    name: '工具规则',
    kind: 'tool_rules',
    enabled: true,
    text: '',
    children: [],
    budget: null,
  }
  const budgeted: PromptTreeNode = { ...group('budgeted', []), budget: 100 }
  const tree = [leaf('a'), budgeted, rules]
  assert.deepEqual(
    move(tree, ['rules'], null, 0).map((n) => n.id),
    ['rules', 'a', 'budgeted'],
  )
  assert.equal(move(tree, ['rules'], 'budgeted', 0), tree)
  assert.equal(move(tree, ['a'], 'rules', 0), tree)
})

test('applyMove refuses moving tool_rules under a budgeted grandparent or moving a group containing it', () => {
  const rules: PromptTreeNode = {
    id: 'rules',
    name: '工具规则',
    kind: 'tool_rules',
    enabled: true,
    text: '',
    children: [],
    budget: null,
  }
  const inner = group('inner', [])
  const grandparent: PromptTreeNode = { ...group('grand', [inner]), budget: 200 }
  const holder = group('holder', [rules])
  const tree = [grandparent, holder]
  assert.equal(ancestorHasBudget(tree, 'inner'), true)
  assert.deepEqual(ancestorIds(tree, 'inner'), ['grand', 'inner'])
  assert.deepEqual(collectSubtreeIds(holder), ['holder', 'rules'])
  assert.equal(move(tree, ['holder'], 'inner', 0), tree)
})

test('isKnownPromptVariable validates plot.recent optional positive integer arg', () => {
  assert.equal(isKnownPromptVariable('plot.recent'), true)
  assert.equal(isKnownPromptVariable('plot.recent:8'), true)
  assert.equal(isKnownPromptVariable('plot.recent: 12 '), true)
  assert.equal(isKnownPromptVariable('plot.recent:0'), false)
  assert.equal(isKnownPromptVariable('plot.recent:-1'), false)
  assert.equal(isKnownPromptVariable('plot.recent:abc'), false)
  assert.equal(isKnownPromptVariable('plot.recent:'), false)
  assert.equal(isKnownPromptVariable('path:characters/hero.md'), true)
})
