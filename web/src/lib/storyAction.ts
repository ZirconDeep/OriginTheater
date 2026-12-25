import type { Trigger } from '../api/client'

/**
 * The story draft controls stay locked until the server draft loaded
 * successfully. A failed GET must not look like an empty draft: saving or
 * continuing from it would overwrite or ignore the hidden server text.
 */
export function playerActionDraftReady(query: {
  isSuccess: boolean
  isFetching?: boolean
  data: { text: string } | undefined
}): boolean {
  return query.isSuccess && query.data !== undefined && !query.isFetching
}

/**
 * The creative story page saves the player action as a draft. An empty or
 * whitespace-only draft clears it; any real text is kept as typed.
 */
export function playerActionDraftForSave(text: string): string {
  return text.trim() === '' ? '' : text
}

/**
 * The immersive story page input still triggers the single director
 * generation entry: non-empty text is the player action, empty continues.
 */
export function storyTrigger(text: string): Trigger {
  const trimmed = text.trim()
  return trimmed ? { type: 'player_action', text: trimmed } : { type: 'continue' }
}
