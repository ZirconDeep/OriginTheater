import type { PromptPresetPayload, PromptPresetUpdate } from '../api/client'
import type { PromptTreeNode } from './promptTree.ts'

export type PresetDraft = {
  system: PromptTreeNode[]
  user: PromptTreeNode[]
  totalBudget: string
}

export function newNodeId(): string {
  return crypto.randomUUID()
}

type WireNode = {
  id?: string
  name: string
  enabled: boolean
  entries: PromptTreeNode['entries']
  text?: string | null
  children?: WireNode[] | null
  budget?: number | null
}

function fromWire(nodes: WireNode[] | null | undefined): PromptTreeNode[] {
  return (nodes ?? []).map((node) => ({
    id: node.id ?? newNodeId(),
    name: node.name,
    enabled: node.enabled,
    entries: node.entries,
    text: node.text ?? null,
    children: fromWire(node.children),
    budget: node.budget ?? null,
  }))
}

function cloneNodes(nodes: PromptTreeNode[]): PromptTreeNode[] {
  return nodes.map((node) => ({ ...node, children: cloneNodes(node.children) }))
}

export function normalizePreset(
  preset: PromptPresetPayload['preset'] | undefined,
): PresetDraft {
  return {
    system: fromWire(preset?.system),
    user: fromWire(preset?.user),
    totalBudget: preset ? String(preset.total_budget ?? '') : '16000',
  }
}

export function createPresetDraft(canonical: PresetDraft): PresetDraft {
  return {
    system: cloneNodes(canonical.system),
    user: cloneNodes(canonical.user),
    totalBudget: canonical.totalBudget,
  }
}

export function toWirePresetNodes(
  nodes: PromptTreeNode[],
): NonNullable<PromptPresetUpdate['system']> {
  return nodes.map((node) => {
    const isGroupRow = node.children.length > 0 || node.text === null
    return {
      id: node.id,
      name: node.name,
      enabled: node.enabled,
      entries: node.entries,
      text: isGroupRow ? null : node.text,
      children: isGroupRow ? toWirePresetNodes(node.children) : undefined,
      budget: node.budget ?? undefined,
    }
  })
}

export function presetDirty(draft: PresetDraft, canonical: PresetDraft): boolean {
  return (
    JSON.stringify(draft.system) !== JSON.stringify(canonical.system) ||
    JSON.stringify(draft.user) !== JSON.stringify(canonical.user) ||
    draft.totalBudget !== canonical.totalBudget
  )
}
