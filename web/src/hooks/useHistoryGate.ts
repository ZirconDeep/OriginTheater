import { HISTORY_REASON_MESSAGES } from '../api/client'
import { useRun } from './useRun'

const UNKNOWN_REASON = '正在确认世界状态…'

export type HistoryGate = {
  /** Blocks every history operation: rollback, branch, switch and cleanup. */
  blockedReason: string | null
}

/**
 * Shared gating for history operations (M3-D5/M3-D6, D38). While the status
 * is unknown (the run query is pending or errored) everything is blocked rather
 * than enabled, so an action can never race the real state. Uncommitted manual
 * changes are surfaced up front via `manual_changes_count`; server-side
 * `workspace_dirty` remains authoritative.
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
      : run.manual_changes_count > 0
        ? '工作区有未提交的手动修改，请先提交或放弃'
        : null
  return { blockedReason: blocking }
}
