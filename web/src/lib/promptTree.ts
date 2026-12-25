/** Pure preset-tree helpers shared by the prompt page and its tests. */

export type PromptTreeNode = {
  id: string
  name: string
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
}

export function isGroup(node: PromptTreeNode): boolean {
  return node.text === null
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
    if (parent === null || parent.text !== null) {
      return nodes
    }
  }
  const siblings = parentId === null ? nodes : (findNode(nodes, parentId)?.children ?? [])
  const target = adjust({ dragIds, index, siblingIds: siblings.map((node) => node.id) })

  const moving = dragIds
    .map((id) => findNode(nodes, id))
    .filter((node): node is PromptTreeNode => node !== null)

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
