import type { PromptPresetPayload, PromptPresetUpdate } from '../api/client'
import { hasToolRules, isToolRules, type PromptTreeNode, type RoundHistoryNode } from './promptTree.ts'

export const DEFAULT_HISTORY_NAME = '本轮历史'
export const DEFAULT_HISTORY_BUDGET: number | null = null
export const DEFAULT_ALLOW_DIRECTOR_LOG = false
export const DEFAULT_TOOL_RULES_NAME = '工具规则'
export const SYNTHETIC_TOOL_RULES_ID = 'tool-rules-default'

function syntheticToolRulesId(used: Set<string>): string {
  if (!used.has(SYNTHETIC_TOOL_RULES_ID)) {
    return SYNTHETIC_TOOL_RULES_ID
  }
  let index = 1
  while (used.has(`${SYNTHETIC_TOOL_RULES_ID}-${index}`)) {
    index += 1
  }
  return `${SYNTHETIC_TOOL_RULES_ID}-${index}`
}

function collectAllIds(nodes: PromptTreeNode[], out: Set<string>): void {
  for (const node of nodes) {
    out.add(node.id)
    collectAllIds(node.children, out)
  }
}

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
  kind?: 'node' | 'tool_rules'
  enabled: boolean
  text?: string | null
  children?: WireNode[] | null
  budget?: number | null
}

function fromWire(nodes: WireNode[] | null | undefined): PromptTreeNode[] {
  return (nodes ?? []).map((node) => {
    const kind = node.kind ?? 'node'
    return {
      id: node.id ?? newNodeId(),
      name: node.name,
      kind,
      enabled: kind === 'tool_rules' ? true : node.enabled,
      text: kind === 'tool_rules' ? '' : (node.text ?? null),
      children: kind === 'tool_rules' ? [] : fromWire(node.children),
      budget: kind === 'tool_rules' ? null : (node.budget ?? null),
    }
  })
}

function fromWireHistory(history: WirePreset['history'] | undefined): RoundHistoryNode {
  return {
    id: history?.id ?? newNodeId(),
    name: history?.name ?? DEFAULT_HISTORY_NAME,
    enabled: history?.enabled ?? true,
    // `null` is an explicit "unlimited"; only a missing value falls back.
    budget: history?.budget !== undefined ? history.budget : DEFAULT_HISTORY_BUDGET,
    allow_director_log: history?.allow_director_log ?? DEFAULT_ALLOW_DIRECTOR_LOG,
  }
}

function cloneNodes(nodes: PromptTreeNode[]): PromptTreeNode[] {
  return nodes.map((node) => ({ ...node, children: cloneNodes(node.children) }))
}

export function normalizePreset(preset: WirePreset | null | undefined): PresetDraft {
  const history = fromWireHistory(preset?.history)
  const system = fromWire(preset?.system)
  const context = fromWire(preset?.context)
  if (!hasToolRules(system)) {
    const used = new Set<string>([history.id])
    collectAllIds(system, used)
    collectAllIds(context, used)
    system.push({
      id: syntheticToolRulesId(used),
      name: DEFAULT_TOOL_RULES_NAME,
      kind: 'tool_rules',
      enabled: true,
      text: '',
      children: [],
      budget: null,
    })
  }
  return {
    system,
    context,
    history,
    historyBudget: history.budget === null ? '' : String(history.budget),
    totalBudget: preset ? String(preset.total_budget ?? '') : '',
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
    if (isToolRules(node)) {
      return {
        id: node.id,
        name: node.name,
        kind: 'tool_rules',
        enabled: true,
        text: '',
      }
    }
    const isGroupRow = node.children.length > 0 || node.text === null
    return {
      id: node.id,
      name: node.name,
      kind: 'node',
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
    allow_director_log: history.allow_director_log,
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
