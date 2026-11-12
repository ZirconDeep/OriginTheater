import type { DirectorEvent } from '../api/client'

export type InteractionBlock = {
  interactionId: string
  /** Every event of the interaction in log order, tool traffic included. */
  entries: DirectorEvent[]
}

/**
 * Split a round's events into per-interaction blocks, keeping the log order.
 *
 * A tool call is paired with its result inside one block. Blocks are keyed by
 * id because a repaired log can interleave two open interactions.
 */
export function interactionBlocks(items: DirectorEvent[]): InteractionBlock[] {
  const blocks = new Map<string, InteractionBlock>()
  for (const item of items) {
    let block = blocks.get(item.interaction_id)
    if (!block) {
      block = { interactionId: item.interaction_id, entries: [] }
      blocks.set(item.interaction_id, block)
    }
    block.entries.push(item)
  }
  return [...blocks.values()]
}

/** The interaction's recorded in-round number, taken from its user event. */
export function interactionNo(entries: DirectorEvent[]): number | null {
  const user = entries.find((entry) => entry.event === 'user')
  const value = user?.interaction_no
  return (
    typeof value === 'number' &&
    Number.isInteger(value) &&
    value > 0
      ? value
      : null
  )
}

/**
 * The pair key of a tool call event and its result event.
 *
 * Call ids come from the model provider and are unique within one reply
 * only: some providers restart at `call_0` on every step. The step is part
 * of the key so a result never lands on a same-named call of another step.
 */
function pairKey(step: number | null | undefined, id: string | null | undefined): string {
  return `${step ?? ''}\u0000${id ?? ''}`
}

/** The key a tool call and its result share. */
export function toolCallKey(call: DirectorEvent): string {
  return pairKey(call.step, call.tool?.call_id ?? call.event_id)
}

/** Pair each tool result with the call it answers. */
export function toolResults(entries: DirectorEvent[]): Map<string, DirectorEvent> {
  const results = new Map<string, DirectorEvent>()
  for (const item of entries) {
    if (item.event === 'tool_result' && item.tool) {
      results.set(
        pairKey(item.step, item.tool.call_id ?? item.in_reply_to ?? item.event_id),
        item,
      )
    }
  }
  return results
}

/** `read characters/k.md`; a tool without a path shows its arguments, or just its name. */
export function toolLineLabel(
  name: string | null | undefined,
  path: string | null | undefined,
  argsSummary: string | null | undefined = undefined,
): string {
  const tool = name ?? '工具'
  if (path) return `${tool} ${path}`
  return argsSummary ? `${tool} ${argsSummary}` : tool
}

/**
 * The tool result summary without the label it is printed next to.
 *
 * The server summary starts with the tool name and path; repeating that on the
 * same line is noise. A tool labelled by its arguments repeats the name only.
 */
export function toolLineSummary(label: string, summary: string | null): string | null {
  if (summary === null) {
    return null
  }
  const tool = label.split(' ')[0] ?? ''
  const head = [label, tool].find((start) => start && summary.startsWith(start))
  if (head === undefined) {
    return summary
  }
  const rest = summary
    .slice(head.length)
    .replace(/^\s*[:：]\s*/, '')
    .trim()
  return rest || null
}
