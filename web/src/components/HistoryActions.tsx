import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'

import { api, historyErrorMessage } from '../api/client'
import { validateLineName } from '../lib/branchName'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { confirmRollback, useAfterHistoryChange } from '../hooks/useHistoryChange'
import { BranchIcon, CheckIcon, CloseIcon, UndoIcon } from './icons'

type Props = {
  worldId: string
  /** The node SHA these actions target. */
  nodeSha: string
  /** When set, both actions are blocked; shown as a tooltip because it applies to every row. */
  reason?: string | null
  /** An extra rollback-only block (「已是当前节点」/「不在当前线路」). */
  rollbackReason?: string | null
}

/**
 * Inline `[回退到此] [从此分支]` bar (图5), reused by story rounds, director
 * records and the world-history tree node rows so every record maps to one node.
 */
export function HistoryActions({ worldId, nodeSha, reason = null, rollbackReason = null }: Props) {
  const historyChange = useAfterHistoryChange(worldId)
  const nextSignal = useUnmountAbortSignal()
  const [naming, setNaming] = useState(false)
  const [name, setName] = useState('')
  const [nameError, setNameError] = useState<string | null>(null)

  const rollbackMutation = useMutation({
    mutationFn: () => api.rollback(worldId, nodeSha, nextSignal()),
    onSuccess: historyChange,
  })
  const branchMutation = useMutation({
    mutationFn: (branchName: string) => api.forkLine(worldId, nodeSha, branchName, nextSignal()),
    onSuccess: historyChange,
  })

  const rollbackBlock = reason ?? rollbackReason
  const busy = rollbackMutation.isPending || branchMutation.isPending

  const onRollback = () => {
    if (!confirmRollback()) {
      return
    }
    rollbackMutation.mutate()
  }

  const submitBranch = () => {
    const error = validateLineName(name)
    if (error !== null) {
      setNameError(error)
      return
    }
    setNameError(null)
    branchMutation.mutate(name)
  }

  const rollbackText =
    rollbackMutation.error !== null ? historyErrorMessage(rollbackMutation.error) : null
  const branchText =
    branchMutation.error !== null ? historyErrorMessage(branchMutation.error) : null

  return (
    <div className="history-actions">
      <button
        type="button"
        className="history-action icon-button"
        aria-label="回退到此节点"
        disabled={rollbackBlock !== null || busy}
        title={rollbackBlock ?? '回退到此节点'}
        onClick={onRollback}
      >
        <UndoIcon />
      </button>
      <button
        type="button"
        className="history-action icon-button"
        aria-label="从此分支"
        disabled={reason !== null || busy}
        title={reason ?? '从此节点创建并切换到新线路'}
        onClick={() => {
          setNaming(true)
          setNameError(null)
        }}
      >
        <BranchIcon />
      </button>

      {/* `reason` blocks every row (interrupted, a run in flight),
          so printing it under each one is noise; it stays a tooltip.
          `rollbackReason` is about this node ("already the current node"). */}
      {rollbackReason !== null && <span className="meta">{rollbackReason}</span>}

      {naming && (
        <span className="history-branch-form">
          <input
            type="text"
            value={name}
            aria-label="新线路名称"
            placeholder="新线路名称"
            disabled={busy}
            onChange={(event) => {
              setName(event.target.value)
              setNameError(null)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                submitBranch()
              } else if (event.key === 'Escape') {
                event.preventDefault()
                event.stopPropagation()
                setNaming(false)
                setName('')
                setNameError(null)
              }
            }}
          />
          <button
            type="button"
            className="history-action icon-button"
            aria-label="创建并切换到该线路"
            disabled={reason !== null || busy}
            title={reason ?? '创建并切换到该线路'}
            onClick={submitBranch}
          >
            <CheckIcon />
          </button>
          <button
            type="button"
            className="history-action icon-button"
            aria-label="取消分支命名"
            title="取消分支命名"
            disabled={busy}
            onClick={() => {
              setNaming(false)
              setName('')
              setNameError(null)
            }}
          >
            <CloseIcon />
          </button>
        </span>
      )}

      {nameError !== null && (
        <span className="error" role="alert">
          {nameError}
        </span>
      )}
      {rollbackText !== null && (
        <span className="error" role="alert">
          {rollbackText}
        </span>
      )}
      {branchText !== null && (
        <span className="error" role="alert">
          {branchText}
        </span>
      )}
    </div>
  )
}
