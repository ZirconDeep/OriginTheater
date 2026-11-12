import { useQueryClient } from '@tanstack/react-query'
import { useCallback } from 'react'
import { useNavigate } from 'react-router-dom'

import { refreshWorld } from '../api/client'

const ROLLBACK_CONFIRM = '回退到此节点？其后内容将从当前线路不再可见，可先「从此分支」保留。'
const EDIT_INPUT_CONFIRM =
  '编辑并重发会先把当前线路重置到这次输入之前，这次输入及其后的记录将从当前线路不再可见。可先在「世界历史 → 清理历史」中保留为线路。继续吗？'

/** The shared confirmation that guards a destructive rollback (M3-D2). */
export function confirmRollback(): boolean {
  return window.confirm(ROLLBACK_CONFIRM)
}

/** The reset half of edit-and-resend is just as destructive as a rollback. */
export function confirmEditInput(): boolean {
  return window.confirm(EDIT_INPUT_CONFIRM)
}

/**
 * The shared side effect of a history operation: the visible state changed, so
 * every dependent query is dropped and the user is sent back to the story view.
 * Used by rollback, branch, line switch and the cleanup 「保留为线路」 action.
 */
export function useAfterHistoryChange(worldId: string): () => void {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  return useCallback(() => {
    refreshWorld(queryClient, worldId)
    navigate(`/worlds/${worldId}`)
  }, [queryClient, navigate, worldId])
}
