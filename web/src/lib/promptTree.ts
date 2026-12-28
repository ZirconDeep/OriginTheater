/** Pure preset-tree helpers shared by the prompt page and its tests. */

export type PromptTreeNodeKind = 'node' | 'tool_rules'

export type PromptTreeNode = {
  id: string
  name: string
  kind?: PromptTreeNodeKind
  enabled: boolean
  text: string | null
  children: PromptTreeNode[]
  budget: number | null
}

/** The single engine node between the world snapshot and the current input. */
export type RoundHistoryNode = {
  id: string
  name: string
  enabled: boolean
  budget: number | null
  allow_director_log: boolean
}

const KNOWN_PROMPT_VARIABLES = new Set([
  'world.name',
  'round.number',
  'round.narrative_path',
  'plot.recent',
  'player',
  'concepts',
  'chat.recent',
])

const POSITIVE_INT_RE = /^[1-9]\d*$/

/** Whether a parsed variable reference (name + optional `:arg`) is supported. */
export function isKnownPromptVariable(name: string): boolean {
  if (KNOWN_PROMPT_VARIABLES.has(name) || name.startsWith('path:')) {
    return true
  }
  if (name.startsWith('plot.recent:')) {
    return POSITIVE_INT_RE.test(name.slice('plot.recent:'.length).trim())
  }
  return false
}

export function isToolRules(node: PromptTreeNode): boolean {
  return node.kind === 'tool_rules'
}

export function isGroup(node: PromptTreeNode): boolean {
  return !isToolRules(node) && node.text === null
}

export function containsToolRules(node: PromptTreeNode): boolean {
  return isToolRules(node) || node.children.some(containsToolRules)
}

export function hasToolRules(nodes: PromptTreeNode[]): boolean {
  return nodes.some(containsToolRules)
}

export function collectSubtreeIds(node: PromptTreeNode): string[] {
  return [node.id, ...node.children.flatMap(collectSubtreeIds)]
}

export function ancestorIds(nodes: PromptTreeNode[], targetId: string | null): string[] {
  if (targetId === null) {
    return []
  }
  const walk = (list: PromptTreeNode[], chain: string[]): string[] | null => {
    for (const node of list) {
      const nextChain = [...chain, node.id]
      if (node.id === targetId) {
        return nextChain
      }
      const found = walk(node.children, nextChain)
      if (found !== null) {
        return found
      }
    }
    return null
  }
  return walk(nodes, []) ?? []
}

export function ancestorHasBudget(nodes: PromptTreeNode[], targetId: string | null): boolean {
  if (targetId === null) {
    return false
  }
  const walk = (list: PromptTreeNode[], budgeted: boolean): boolean | null => {
    for (const node of list) {
      if (node.id === targetId) {
        return budgeted || node.budget !== null
      }
      const found = walk(node.children, budgeted || node.budget !== null)
      if (found !== null) {
        return found
      }
    }
    return null
  }
  return walk(nodes, false) ?? false
}

export function findNode(nodes: PromptTreeNode[], id: string): PromptTreeNode | null {
  for (const node of nodes) {
    if (node.id === id) {
      return node
    }
    const child = findNode(node.children, id)
    if (child) {
      return child
    }
  }
  return null
}

export function removeNode(nodes: PromptTreeNode[], id: string): PromptTreeNode[] {
  return nodes
    .filter((node) => node.id !== id)
    .map((node) => ({ ...node, children: removeNode(node.children, id) }))
}
/**
 * Apply a react-arborist move to a node list (same parent reorders, a new
 * parent re-parents). The reported index counts the dragged rows as still in
 * place, so it goes through the library's adjustMoveIndex first.
 */
export function applyMove(
  adjust: (args: { dragIds: string[]; index: number; siblingIds: string[] }) => number,
  nodes: PromptTreeNode[],
  dragIds: string[],
  parentId: string | null,
  index: number,
): PromptTreeNode[] {
  if (dragIds.length === 0) {
    return nodes
  }
  if (parentId !== null) {
    const parent = findNode(nodes, parentId)
    if (parent === null || !isGroup(parent)) {
      return nodes
    }
  }
  const siblings = parentId === null ? nodes : (findNode(nodes, parentId)?.children ?? [])
  const target = adjust({ dragIds, index, siblingIds: siblings.map((node) => node.id) })

  const moving = dragIds
    .map((id) => findNode(nodes, id))
    .filter((node): node is PromptTreeNode => node !== null)
  if (moving.some(containsToolRules) && ancestorHasBudget(nodes, parentId)) {
    return nodes
  }

  let detached = nodes
  for (const id of dragIds) {
    detached = removeNode(detached, id)
  }
  if (moving.length === 0) {
    return nodes
  }

  const insert = (list: PromptTreeNode[]): PromptTreeNode[] => {
    if (parentId === null) {
      const next = [...list]
      next.splice(Math.min(target, next.length), 0, ...moving)
      return next
    }
    return list.map((node) => {
      if (node.id === parentId) {
        const children = [...node.children]
        children.splice(Math.min(target, children.length), 0, ...moving)
        return { ...node, children }
      }
      return { ...node, children: insert(node.children) }
    })
  }
  return insert(detached)
}
