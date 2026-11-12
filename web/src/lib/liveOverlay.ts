import type { DirectorEvent, RunState } from '../api/client'

/** The in-flight output the run endpoint carries. */
export type LivePayload = NonNullable<RunState['live']>

export type LiveText = Pick<LivePayload, 'interaction_id' | 'step'>
type LiveTool = NonNullable<LivePayload['tools']>[number]

const TERMINAL_EVENTS = new Set(['assistant', 'failed', 'rejected'])

/**
 * Whether the persisted thread already shows the reply the live text belongs to.
 *
 * The thread wins as soon as this interaction has any non-user event at the
 * live step or a later one, or has already ended (assistant/failed/rejected).
 */
export function isLiveTextCovered(live: LiveText, messages: readonly DirectorEvent[]): boolean {
  return messages.some(
    (item) =>
      item.interaction_id === live.interaction_id &&
      (TERMINAL_EVENTS.has(item.event) ||
        (item.event !== 'user' && typeof item.step === 'number' && item.step >= live.step)),
  )
}

/** Whether the persisted thread already has the tool call this live line shows. */
export function isLiveToolCovered(
  live: Pick<LivePayload, 'interaction_id'>,
  tool: Pick<LiveTool, 'step' | 'call_id'>,
  messages: readonly DirectorEvent[],
): boolean {
  return messages.some(
    (item) =>
      item.interaction_id === live.interaction_id &&
      item.event === 'tool_call' &&
      item.step === tool.step &&
      item.tool?.call_id === tool.call_id,
  )
}
