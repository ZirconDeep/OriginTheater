import { HISTORY_REASON_MESSAGES } from '../api/client'
import { useRun } from './useRun'

const UNKNOWN_REASON = '正在确认世界状态…'

export type HistoryGate = {
  /** Blocks every history operation: rollback, branch, switch and cleanup. */
  blockedReason: string | null
}

/**
 * Shared gating for history operations (M3-D5/M3-D6). While the status is
 * unknown (the run query is pending or errored) everything is blocked rather
 * than enabled, so an action can never race the real state. A dirty working
 * tree is not detected up front; the server reports it as `workspace_dirty`.
 */
export function useHistoryGate(worldId: string, enabled: boolean): HistoryGate {
  const runQuery = useRun(worldId, enabled)
  const run = runQuery.data
  if (runQuery.isError || run === undefined) {
    return { blockedReason: UNKNOWN_REASON }
  }
  const blocking = run.busy
    ? HISTORY_REASON_MESSAGES.generating
    : run.pending_change_set !== null
      ? HISTORY_REASON_MESSAGES.pending
      : null
  return { blockedReason: blocking }
}
