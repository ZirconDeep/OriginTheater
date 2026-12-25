import type { PromptPreviewRequest, PromptPreviewResult } from '../api/client'

export type PreviewGroup = 'system' | 'context' | 'history'

/** What the inline preview expands: one node, one group, or the whole request. */
export type PreviewTarget =
  | { kind: 'off' }
  | { kind: 'full' }
  | { kind: 'group'; group: PreviewGroup }
  | { kind: 'node'; id: string }

export const PREVIEW_OFF: PreviewTarget = { kind: 'off' }

/**
 * The preview request for a target. Only the full-request target leaves both
 * include fields null; that is what makes the server append the current input
 * tail placeholder after system, context and history.
 */
export function previewRequest(
  target: PreviewTarget,
  worldId: string | null,
): PromptPreviewRequest {
  return {
    world_id: worldId || null,
    include_node: target.kind === 'node' ? target.id : null,
    include_group: target.kind === 'group' ? target.group : null,
  }
}

/** A stable cache-key suffix; node ids are encoded and cannot collide with full/group keys. */
export function previewKey(target: PreviewTarget): string {
  switch (target.kind) {
    case 'off':
      return ''
    case 'full':
      return '#full'
    case 'group':
      return `#group:${target.group}`
    case 'node':
      return `#node:${encodeURIComponent(target.id)}`
  }
}

type HistoryStats = Pick<
  PromptPreviewResult,
  | 'history_included'
  | 'history_evicted'
  | 'history_completed'
  | 'history_chars'
  | 'history_enabled'
  | 'history_available'
>

/** The history part of the preview stats line, in the author's language. */
export function historyStatsText(preview: HistoryStats): string {
  if (!preview.history_available) {
    return '本轮历史：未选择世界，无法预览'
  }
  if (!preview.history_enabled) {
    return '本轮历史：已禁用'
  }
  const parts = [
    `本轮历史 ${preview.history_included}/${preview.history_completed} 条已完成交互`,
    `${preview.history_chars} 字符`,
  ]
  if (preview.history_evicted > 0) {
    parts.push(`已移出最旧 ${preview.history_evicted} 条`)
  }
  return parts.join(' · ')
}
