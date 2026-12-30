import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import {
  api,
  apiErrorDetails,
  HISTORY_REASON_MESSAGES,
  historyErrorMessage,
  queryKeys,
  refreshWorld,
} from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { opLabel } from './changeSetDisplay'
import { ErrorAlert } from './ErrorAlert'
import { UnifiedDiff } from './UnifiedDiff'

type Props = {
  worldId: string
  count: number
}

function ActionError({ error }: { error: unknown }) {
  if (!error) {
    return null
  }
  const paths = apiErrorDetails(error)?.paths ?? []
  return (
    <div className="error" role="alert">
      <p style={{ margin: 0 }}>{historyErrorMessage(error)}</p>
      {paths.length > 0 && (
        <p className="meta" style={{ margin: '0.2rem 0 0' }}>
          相关路径：{paths.map((path) => path).join('、')}
        </p>
      )}
    </div>
  )
}

export function ManualChangesPanel({ worldId, count }: Props) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const [note, setNote] = useState('')

  const changesQuery = useQuery({
    queryKey: queryKeys.changes(worldId),
    queryFn: ({ signal }) => api.changes(worldId, signal),
    enabled: count > 0,
  })

  const commitMutation = useMutation({
    mutationFn: () => api.commitChanges(worldId, note.trim() || null, nextSignal()),
    onSuccess: () => {
      setNote('')
      refreshWorld(queryClient, worldId)
    },
  })

  const discardMutation = useMutation({
    mutationFn: (paths: string[] | null) => api.discardChanges(worldId, paths, nextSignal()),
    onSuccess: () => {
      refreshWorld(queryClient, worldId)
    },
  })

  if (count <= 0) {
    return null
  }

  const data = changesQuery.data
  const files = data?.files ?? []
  const staged = data?.staged ?? []
  const forbidden = files.filter((file) => !file.allowed)
  const busy = commitMutation.isPending || discardMutation.isPending
  const canCommit = Boolean(data?.can_commit) && !busy
  const hasStaged = staged.length > 0
  const actionError = commitMutation.error ?? discardMutation.error
  const titleSuffix = hasStaged ? `，暂存 ${staged.length} 个` : ''

  return (
    <section className="manual-changes-panel" aria-label="未提交的手动修改">
      <div className="card-header">
        <h2>
          未提交的手动修改（{data ? files.length : count} 个文件{titleSuffix}）
        </h2>
        <span className="meta">
          {data === undefined
            ? changesQuery.isError
              ? '读取改动详情失败'
              : '正在读取改动详情…'
            : data.in_round
              ? `提交后将作为第${data.round}轮历史进入上下文，不改变轮初前缀`
              : '提交后将生成手动节点，提交或放弃后才能继续交互'}
        </span>
      </div>

      {hasStaged && (
        <p className="error" role="alert">
          Git 暂存区存在未提交改动（{staged.join('、')}），请先在外部 Git 中取消暂存或提交。
        </p>
      )}
      {forbidden.length > 0 && (
        <p className="error" role="alert">
          包含不能提交的系统文件或不支持的文件（{forbidden.map((file) => file.path).join('、')}），请先还原。
        </p>
      )}
      {data?.blocked_reason &&
        data.blocked_reason !== 'staged' &&
        data.blocked_reason !== 'forbidden_changes' && (
          <p className="meta">
            当前不可提交：{HISTORY_REASON_MESSAGES[data.blocked_reason] ?? data.blocked_reason}
          </p>
        )}

      <div className="manual-changes-actions">
        <form
          className="manual-changes-form"
          onSubmit={(event) => {
            event.preventDefault()
            if (canCommit) {
              discardMutation.reset()
              commitMutation.mutate()
            }
          }}
        >
          <input
            type="text"
            className="manual-changes-note"
            aria-label="提交备注"
            placeholder="可选提交备注"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            disabled={busy || !data?.can_commit}
          />
          <button type="submit" disabled={!canCommit}>
            {commitMutation.isPending ? '提交中…' : '提交修改'}
          </button>
        </form>
        <button
          type="button"
          disabled={busy || hasStaged || files.length === 0}
          onClick={() => {
            if (window.confirm('确定放弃全部未提交的手动修改并还原到上次提交吗？')) {
              commitMutation.reset()
              discardMutation.mutate(null)
            }
          }}
        >
          放弃全部
        </button>
      </div>

      <ErrorAlert error={changesQuery.error} prefix="无法读取手动修改：" />
      <ActionError error={actionError} />

      <div className="manual-changes-list">
        {changesQuery.isPending && <p className="meta">正在计算差异…</p>}
        {files.map((file) => (
          <div key={file.path} className="manual-change-file">
            <div className="manual-change-file-head">
              <code>{file.path}</code>
              <span className="meta">· {opLabel(file.op)}</span>
              {!file.allowed && <span className="badge error-badge">不可提交</span>}
              <button
                type="button"
                className="history-action"
                disabled={busy || hasStaged}
                onClick={() => {
                  if (window.confirm(`确定还原 ${file.path} 到上次提交吗？`)) {
                    commitMutation.reset()
                    discardMutation.mutate([file.path])
                  }
                }}
              >
                还原
              </button>
            </div>
            {file.reason && (
              <p className="error" role="alert">
                {file.reason}
              </p>
            )}
            {file.warning && <p className="meta">提示（不阻止提交）：{file.warning}</p>}
            <details open>
              <summary className="meta">差异内容</summary>
              <UnifiedDiff diff={file.diff} />
            </details>
          </div>
        ))}
      </div>
    </section>
  )
}
