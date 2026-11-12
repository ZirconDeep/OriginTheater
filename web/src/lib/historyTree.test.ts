import assert from 'node:assert/strict'
import { test } from 'node:test'

import type { LinePayload, GitHistoryNode } from '../api/client'
import {
  buildEdges,
  buildTree,
  historyNodeLabel,
  layoutTree,
  lineLanesByNode,
  lineColor,
  tipLineNamesOf,
  lineOrder,
  nodesOnLine,
} from './historyTree.ts'

function node(
  sha: string,
  parents: string[],
  at = '2026-01-01T00:00:00Z',
  extra: Partial<GitHistoryNode> = {},
): GitHistoryNode {
  return {
    sha,
    short: sha.slice(0, 7),
    subject: `subject ${sha}`,
    at,
    parents,
    branch_point: false,
    ...extra,
  }
}

function depthCol(nodes: ReturnType<typeof layoutTree>['nodes']) {
  const out = new Map<string, { depth: number; col: number }>()
  for (const item of nodes) {
    out.set(item.node.sha, { depth: item.depth, col: item.col })
  }
  return out
}

test('linear chain lays out as one column, newest tip deepest', () => {
  const nodes = [
    node('a', []),
    node('b', ['a']),
    node('c', ['b']),
  ]
  const layout = layoutTree(buildTree(nodes))
  const placed = depthCol(layout.nodes)
  assert.equal(placed.get('a')?.depth, 0)
  assert.equal(placed.get('b')?.depth, 1)
  assert.equal(placed.get('c')?.depth, 2)
  assert.equal(placed.get('a')?.col, 0)
  assert.equal(placed.get('b')?.col, 0)
  assert.equal(placed.get('c')?.col, 0)
  assert.equal(layout.maxDepth, 2)
})

test('node label uses the subject and falls back to the short sha when blank', () => {
  assert.equal(
    historyNodeLabel(node('abcdef123', [], '2026-01-01T00:00:00Z', { subject: '第一轮' })),
    '第一轮',
  )
  assert.equal(
    historyNodeLabel(node('abcdef123', [], '2026-01-01T00:00:00Z', { subject: '   ' })),
    'abcdef1',
  )
})

test('siblings share one row and get separate columns; fork parent centers', () => {
  // init -> r10 -> {r11 (main), old9 (branch)}
  const nodes = [
    node('init', []),
    node('r8', ['init']),
    node('r10', ['r8']),
    node('old9', ['r10']),
    node('r11', ['r10']),
  ]
  const layout = layoutTree(buildTree(nodes))
  const placed = depthCol(layout.nodes)
  const fork = placed.get('r10')
  const left = placed.get('old9')
  const right = placed.get('r11')
  // same generation row
  assert.equal(left?.depth, right?.depth)
  // parent centered between its two children
  assert.equal(fork?.col, (left!.col + right!.col) / 2)
  assert.equal(layout.maxCol, 1)
})

test('unknown parents degrade into roots instead of throwing', () => {
  const nodes = [
    node('a', ['missing']),
    node('b', []),
  ]
  const tree = buildTree(nodes)
  assert.equal(tree.length, 2)
  const layout = layoutTree(tree)
  assert.equal(layout.nodes.length, 2)
})

test('edges pair every non-root node with its known parent', () => {
  const nodes = [
    node('a', []),
    node('b', ['a']),
    node('c', ['b']),
    node('d', ['a']),
  ]
  const layout = layoutTree(buildTree(nodes))
  const edges = buildEdges(layout.nodes)
  assert.deepEqual(
    edges.map((edge) => `${edge.parent.sha}->${edge.child.sha}`).sort(),
    ['a->b', 'a->d', 'b->c'],
  )
})

test('line order is current first, then deeper tips, then name', () => {
  const lines = [
    { name: 'keep-aa', tip: 'k', current: false },
    { name: 'main', tip: 'm', current: true },
    { name: 'old-zz', tip: 'o', current: false },
  ]
  const depth = new Map<string, number>([
    ['k', 5],
    ['m', 9],
    ['o', 5],
  ])
  const order = lineOrder(lines, 'main', depth)
  assert.equal(order.get('main'), 0)
  // same tip depth -> name order
  assert.equal(order.get('keep-aa'), 1)
  assert.equal(order.get('old-zz'), 2)
})

test('line color cycles through the palette deterministically', () => {
  assert.equal(lineColor(0), lineColor(8))
  assert.notEqual(lineColor(0), lineColor(1))
})

test('current-line membership follows ancestry, including another line tip', () => {
  const nodes = [
    node('root', []),
    node('a', ['root']),
    node('b', ['a'], undefined, { tips: ['alt-line'] }),
    node('c', ['b'], undefined, { tips: ['main'] }),
    node('x', ['a']),
    node('y', ['x'], undefined, { tips: ['alt-line-2'] }),
  ]
  assert.deepEqual([...nodesOnLine(nodes, 'c')].sort(), ['a', 'b', 'c', 'root'])
  // A middle node exclusive to another line is not on the current line,
  // even though it is not any branch tip itself.
  assert.equal(nodesOnLine(nodes, 'c').has('x'), false)
  assert.equal(nodesOnLine(nodes, 'c').has('y'), false)
  assert.deepEqual([...nodesOnLine(nodes, undefined)], [])
})

test('line names describe tips at the node, not arbitrary ancestry', () => {
  const lines: LinePayload[] = [
    { name: 'main', tip: 'c', current: true },
    { name: 'alt-line', tip: 'b', current: false },
  ]
  const nodes = [
    node('a', ['root']),
    node('b', ['a'], undefined, { tips: ['alt-line'] }),
    node('c', ['b'], undefined, { tips: ['main'] }),
  ]
  assert.deepEqual(tipLineNamesOf(nodes[0], lines), [])
  assert.deepEqual(tipLineNamesOf(nodes[1], lines), ['alt-line'])
  assert.deepEqual(tipLineNamesOf(nodes[2], lines), ['main'])
})

test('node and edge coloring follows each line ancestry, current line first', () => {
  const nodes = [
    node('root', []),
    node('a', ['root']),
    node('b', ['a']),
    node('x', ['a']),
    node('y', ['x']),
  ]
  const lines: LinePayload[] = [
    { name: 'main', tip: 'b', current: true },
    { name: 'alt-line', tip: 'y', current: false },
  ]
  const indexes = new Map([
    ['main', 0],
    ['alt-line', 1],
  ])
  const lanes = lineLanesByNode(nodes, lines, indexes)
  assert.equal(lanes.get('root'), 0)
  assert.equal(lanes.get('a'), 0)
  assert.equal(lanes.get('b'), 0)
  assert.equal(lanes.get('x'), 1)
  assert.equal(lanes.get('y'), 1)
})

test('commit-time ordering keeps sibling order stable', () => {
  // Children listed newer-first in the payload; layout sorts them oldest-first
  // so the row reads left-to-right along time.
  const nodes = [
    node('fork', []),
    node('newer', ['fork'], '2026-01-03T00:00:00Z'),
    node('older', ['fork'], '2026-01-02T00:00:00Z'),
  ]
  const layout = layoutTree(buildTree(nodes))
  const placed = depthCol(layout.nodes)
  assert.ok((placed.get('older')?.col as number) < (placed.get('newer')?.col as number))
})
