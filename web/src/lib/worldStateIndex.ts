import type { TreeConcept } from '../api/client'

export type CharacterEntity = { id: string; title: string; members: TreeConcept[] }
export type DirNode = { type: 'dir'; path: string; children: WorldStateTreeNode[] }
export type FileNode = { type: 'file'; concept: TreeConcept }
export type WorldStateTreeNode = DirNode | FileNode
export type WorldStateIndex = { characters: CharacterEntity[]; tree: WorldStateTreeNode[] }

const INDEX_PATH = 'index.md'
const CHARACTER_TYPE = 'Character'

export function buildWorldStateIndex(concepts: TreeConcept[]): WorldStateIndex {
  const groups = new Map<string, TreeConcept[]>()
  for (const concept of concepts) {
    if (concept.invalid || !concept.entity) continue
    const members = groups.get(concept.entity) ?? []
    members.push(concept)
    groups.set(concept.entity, members)
  }
  const characters: CharacterEntity[] = []
  for (const [id, members] of groups) {
    const ordered = [...members].sort((left, right) => left.path.localeCompare(right.path))
    const character = ordered.find((member) => member.type === CHARACTER_TYPE)
    if (character === undefined) continue
    characters.push({ id, title: character.title ?? id, members: ordered })
  }
  characters.sort((left, right) => left.id.localeCompare(right.id))

  const dirs = new Map<string, DirNode>()
  const roots: WorldStateTreeNode[] = []
  const seen = new Set<string>()
  for (const concept of concepts) {
    if (concept.path === INDEX_PATH || seen.has(concept.path)) continue
    seen.add(concept.path)
    const parts = concept.path.split('/')
    let level = roots
    for (let index = 0; index < parts.length - 1; index += 1) {
      const dirPath = parts.slice(0, index + 1).join('/')
      let dir = dirs.get(dirPath)
      if (dir === undefined) {
        dir = { type: 'dir', path: dirPath, children: [] }
        dirs.set(dirPath, dir)
        level.push(dir)
      }
      level = dir.children
    }
    level.push({ type: 'file', concept })
  }
  const sortNodes = (nodes: WorldStateTreeNode[]) => {
    nodes.sort((left, right) => {
      if (left.type !== right.type) return left.type === 'dir' ? -1 : 1
      if (left.type === 'file' && right.type === 'file') {
        const leftIndex = left.concept.path.endsWith('/index.md')
        const rightIndex = right.concept.path.endsWith('/index.md')
        if (leftIndex !== rightIndex) return leftIndex ? -1 : 1
      }
      return 0
    })
    for (const node of nodes) {
      if (node.type === 'dir') sortNodes(node.children)
    }
  }
  sortNodes(roots)
  return { characters, tree: roots }
}
