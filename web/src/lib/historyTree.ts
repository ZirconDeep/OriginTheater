import type { GitHistoryNode, LinePayload } from '../api/client'

/**
 * Generation-tree layout for the whole-library history: y is the generation
 * depth from the root (siblings share a row), x is the Reingold–Tilford
 * centered-subtree column. The tree grows top-down: the root sits at the
 * top, history flows downward with the conversation.
 */

export type HistoryTreeNode = {
  node: GitHistoryNode
  /** Children sorted oldest-first by commit time (stable: API order tiebreak). */
  children: HistoryTreeNode[]
}

export type LaidOutNode = {
  node: GitHistoryNode
  /** Generation depth from the root; siblings share the same depth. */
  depth: number
  /** Centered-subtree column; leaf columns are 0, 1, 2… */
  col: number
}

export type TreeLayout = {
  /** Roots (normally exactly one: the init commit). */
  roots: HistoryTreeNode[]
  nodes: LaidOutNode[]
  maxDepth: number
  maxCol: number
}

/** The short label on a history node: its commit subject, or its sha when blank. */
export function historyNodeLabel(node: Pick<GitHistoryNode, 'subject' | 'short'>): string {
  return node.subject.trim() || node.short
}

/** Every node reachable from a line tip through its known parents. */
export function nodesOnLine(
  nodes: GitHistoryNode[],
  tip: string | null | undefined,
): Set<string> {
  const bySha = new Map(nodes.map((node) => [node.sha, node]))
  const onLine = new Set<string>()
  let current = tip ?? undefined
  while (current !== undefined && !onLine.has(current)) {
    const node = bySha.get(current)
    if (node === undefined) break
    onLine.add(current)
    current = (node.parents ?? []).find((parent) => bySha.has(parent))
  }
  return onLine
}

/** Names of the lines whose tip is this node. */
export function tipLineNamesOf(node: GitHistoryNode, lines: LinePayload[]): string[] {
  const tips = new Set(node.tips ?? [])
  return lines.filter((line) => tips.has(line.name)).map((line) => line.name)
}

/** The first ordered line containing each node; shared ancestors keep the earlier lane. */
export function lineLanesByNode(
  nodes: GitHistoryNode[],
  lines: LinePayload[],
  lineIndexes: Map<string, number>,
): Map<string, number> {
  const lanes = new Map<string, number>()
  const ordered = [...lines].sort(
    (left, right) =>
      (lineIndexes.get(left.name) ?? 0) - (lineIndexes.get(right.name) ?? 0),
  )
  for (const line of ordered) {
    const lane = lineIndexes.get(line.name) ?? 0
    for (const sha of nodesOnLine(nodes, line.tip)) {
      if (!lanes.has(sha)) lanes.set(sha, lane)
    }
  }
  return lanes
}

/**
 * Build the parent/child tree from the node list. History is a DAG without
 * merges, so every node has at most one parent and unknown parents become roots.
 */
export function buildTree(nodes: GitHistoryNode[]): HistoryTreeNode[] {
  const bySha = new Map<string, HistoryTreeNode>()
  for (const node of nodes) {
    bySha.set(node.sha, { node, children: [] })
  }
  const roots: HistoryTreeNode[] = []
  const order = new Map<string, number>()
  const parentOf = new Map<string, string>()
  nodes.forEach((node, index) => {
    order.set(node.sha, index)
    const parentSha = (node.parents ?? []).find((parent) => bySha.has(parent))
    if (parentSha !== undefined) parentOf.set(node.sha, parentSha)
  })
  const byTime = (left: HistoryTreeNode, right: HistoryTreeNode) => {
    if (left.node.at !== right.node.at) return left.node.at < right.node.at ? -1 : 1
    return (order.get(left.node.sha) ?? 0) - (order.get(right.node.sha) ?? 0)
  }
  for (const node of nodes) {
    const self = bySha.get(node.sha) as HistoryTreeNode
    const parentSha = parentOf.get(node.sha)
    const parent = parentSha === undefined ? undefined : bySha.get(parentSha)
    if (parent === undefined) {
      roots.push(self)
    } else {
      parent.children.push(self)
    }
  }
  for (const treeNode of bySha.values()) {
    treeNode.children.sort(byTime)
  }
  return roots
}

/** Reingold–Tilford style: parents centered over their children; leaves 1 column apart. */
export function layoutTree(roots: HistoryTreeNode[]): TreeLayout {
  const nodes: LaidOutNode[] = []
  const maxDepth = { value: 0 }
  let maxCol = 0

  // Post-order walk: lay out children, center the parent between its outer
  // children. Subtrees of separate roots never share columns; each root starts
  // after the previous root's rightmost leaf.
  let nextLeaf = 0
  const place = (treeNode: HistoryTreeNode, depth: number): number => {
    if (depth > maxDepth.value) maxDepth.value = depth
    let col: number
    if (treeNode.children.length === 0) {
      col = nextLeaf
      nextLeaf += 1
    } else {
      const cols = treeNode.children.map((child) => place(child, depth + 1))
      col = (Math.min(...cols) + Math.max(...cols)) / 2
    }
    nodes.push({ node: treeNode.node, depth, col })
    if (col > maxCol) maxCol = col
    return col
  }
  for (const root of roots) {
    place(root, 0)
  }
  return { roots, nodes, maxDepth: maxDepth.value, maxCol }
}

/** Tree column -> x center. Leaf columns are integers; parent columns can be .5. */
export function columnX(col: number, columnWidth: number): number {
  return col * columnWidth
}

/** Line color per line index, cycling through themeable CSS custom properties. */
const LINE_HUES = [212, 24, 148, 286, 46, 320, 176, 264]

export function lineColor(lineIndex: number): string {
  const slot = lineIndex % LINE_HUES.length
  return `var(--ot-lane-${slot}, hsl(${LINE_HUES[slot]} 62% 52%))`
}

/** Map each line to a stable index: current line first, then by tip depth (new first), then name. */
export function lineOrder(
  lines: LinePayload[],
  currentLine: string,
  depthBySha: Map<string, number>,
): Map<string, number> {
  const current = lines.find((line) => line.current) ?? lines.find(
    (line) => line.name === currentLine,
  )
  const others = lines
    .filter((line) => line !== current)
    .sort((left, right) => {
      const dl = depthBySha.get(left.tip) ?? -1
      const dr = depthBySha.get(right.tip) ?? -1
      if (dl !== dr) return dr - dl
      return left.name.localeCompare(right.name)
    })
  const ordered = current === undefined ? others : [current, ...others]
  const index = new Map<string, number>()
  ordered.forEach((line, position) => index.set(line.name, position))
  return index
}

/** Edge from parent to child for the SVG layer. */
export type TreeEdge = {
  parent: GitHistoryNode
  child: GitHistoryNode
  parentDepth: number
  childDepth: number
  parentCol: number
  childCol: number
}

export function buildEdges(nodes: LaidOutNode[]): TreeEdge[] {
  const bySha = new Map<string, LaidOutNode>()
  for (const item of nodes) {
    bySha.set(item.node.sha, item)
  }
  const edges: TreeEdge[] = []
  for (const child of nodes) {
    const parentSha = (child.node.parents ?? []).find((parent) => bySha.has(parent))
    if (parentSha === undefined) continue
    const parent = bySha.get(parentSha) as LaidOutNode
    if (child.depth !== parent.depth + 1) continue
    edges.push({
      parent: parent.node,
      child: child.node,
      parentDepth: parent.depth,
      childDepth: child.depth,
      parentCol: parent.col,
      childCol: child.col,
    })
  }
  return edges
}
