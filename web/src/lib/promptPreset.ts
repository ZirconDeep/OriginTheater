import type { PromptPresetPayload, PromptPresetUpdate } from '../api/client'
import type { PromptTreeNode, RoundHistoryNode } from './promptTree.ts'

export const DEFAULT_HISTORY_NAME = '本轮历史'
export const DEFAULT_HISTORY_BUDGET = 16000

export type PresetDraft = {
  system: PromptTreeNode[]
  context: PromptTreeNode[]
  history: RoundHistoryNode
  historyBudget: string
  totalBudget: string
}

export function isValidBudgetInput(raw: string): boolean {
  const trimmed = raw.trim()
  if (trimmed === '') {
    return true
  }
  const parsed = Number(trimmed)
  return Number.isInteger(parsed) && parsed > 0
}

type WirePreset = NonNullable<PromptPresetPayload['preset']>

export function newNodeId(): string {
  return crypto.randomUUID()
}

type WireNode = {
  id?: string
  name: string
  enabled: boolean
  text?: string | null
  children?: WireNode[] | null
  budget?: number | null
}

function fromWire(nodes: WireNode[] | null | undefined): PromptTreeNode[] {
  return (nodes ?? []).map((node) => ({
    id: node.id ?? newNodeId(),
    name: node.name,
    enabled: node.enabled,
    text: node.text ?? null,
    children: fromWire(node.children),
    budget: node.budget ?? null,
  }))
}

function fromWireHistory(history: WirePreset['history'] | undefined): RoundHistoryNode {
  return {
    id: history?.id ?? newNodeId(),
    name: history?.name ?? DEFAULT_HISTORY_NAME,
    enabled: history?.enabled ?? true,
    // `null` is an explicit "unlimited"; only a missing value falls back.
    budget: history?.budget !== undefined ? history.budget : DEFAULT_HISTORY_BUDGET,
  }
}

function cloneNodes(nodes: PromptTreeNode[]): PromptTreeNode[] {
  return nodes.map((node) => ({ ...node, children: cloneNodes(node.children) }))
}

export function normalizePreset(preset: WirePreset | null | undefined): PresetDraft {
  const history = fromWireHistory(preset?.history)
  return {
    system: fromWire(preset?.system),
    context: fromWire(preset?.context),
    history,
    historyBudget: history.budget === null ? '' : String(history.budget),
    totalBudget: preset ? String(preset.total_budget ?? '') : '16000',
  }
}

export function createPresetDraft(canonical: PresetDraft): PresetDraft {
  return {
    system: cloneNodes(canonical.system),
    context: cloneNodes(canonical.context),
    history: { ...canonical.history },
    historyBudget: canonical.historyBudget,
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
      text: isGroupRow ? null : node.text,
      children: isGroupRow ? toWirePresetNodes(node.children) : undefined,
      budget: node.budget ?? undefined,
    }
  })
}

export function toWireHistory(history: RoundHistoryNode): PromptPresetUpdate['history'] {
  return {
    id: history.id,
    name: history.name,
    enabled: history.enabled,
    // Keep null: for history it means unlimited, not "use the default".
    budget: history.budget,
  }
}

export function toWirePreset(draft: PresetDraft, presetId?: string): PromptPresetUpdate {
  const totalBudget = draft.totalBudget.trim()
  const historyBudget = draft.historyBudget.trim()
  return {
    schema_version: 2,
    ...(presetId ? { preset_id: presetId } : {}),
    total_budget: totalBudget === '' ? null : Number(totalBudget),
    system: toWirePresetNodes(draft.system),
    context: toWirePresetNodes(draft.context),
    history: toWireHistory({
      ...draft.history,
      // Keep null: for history it means unlimited, not "use the default".
      budget: historyBudget === '' ? null : Number(historyBudget),
    }),
  }
}

export function presetDirty(draft: PresetDraft, canonical: PresetDraft): boolean {
  return (
    JSON.stringify(draft.system) !== JSON.stringify(canonical.system) ||
    JSON.stringify(draft.context) !== JSON.stringify(canonical.context) ||
    JSON.stringify(draft.history) !== JSON.stringify(canonical.history) ||
    draft.historyBudget !== canonical.historyBudget ||
    draft.totalBudget !== canonical.totalBudget
  )
}
