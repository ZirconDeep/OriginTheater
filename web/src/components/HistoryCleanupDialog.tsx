import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, historyErrorMessage, queryKeys, refreshWorld, type CleanupPreview } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { useAfterHistoryChange } from '../hooks/useHistoryChange'
import { formatTime } from '../lib/format'
import { ErrorAlert } from './ErrorAlert'
import { BranchIcon, CloseIcon, TrashIcon } from './icons'

const CLEANUP_TYPE_LABELS: Record<string, string> = {
  commit: '节点',
  tree: '目录树',
  blob: '文件内容',
  tag: '标签',
}

function formatBytes(bytes: number): string {
  return `${bytes.toLocaleString('zh-CN')} 字节`
}

export function CleanupDialog({
  worldId,
  reason,
  onClose,
}: {
  worldId: string
  reason: string | null
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const historyChange = useAfterHistoryChange(worldId)
  const previewQuery = useQuery({
    queryKey: queryKeys.cleanupPreview(worldId),
    queryFn: ({ signal }) => api.cleanupPreview(worldId, signal),
  })

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const invalidateAfterCleanup = () => {
    refreshWorld(queryClient, worldId)
  }

  // Creating a line switches the world, so it takes the same full refresh and
  // navigation as every other history operation.
  const keepMutation = useMutation({
    mutationFn: (sha: string) =>
      api.forkLine(worldId, sha, `keep-${sha.slice(0, 8)}`, nextSignal()),
    onSuccess: historyChange,
  })
  const runMutation = useMutation({
    mutationFn: () => api.cleanupRun(worldId, nextSignal()),
    onSuccess: invalidateAfterCleanup,
  })

  const cleanupBusy = keepMutation.isPending || runMutation.isPending
  const previewReady =
    previewQuery.isSuccess && !previewQuery.isFetching && !previewQuery.isError

  const onRun = () => {
    const summary = previewQuery.data
    const countLabel = summary
      ? `将永久删除 ${summary.objects.count} 个不可达对象（${formatBytes(summary.objects.bytes)}）`
      : '将永久删除不可达对象'
    const confirmed = window.confirm(`${countLabel}，不可撤销。确定继续吗？`)
    if (!confirmed) {
      return
    }
    runMutation.mutate()
  }

  const preview: CleanupPreview | undefined = previewQuery.data
  const types = Object.entries(preview?.objects.types ?? {})

  return (
    <div className="cleanup-overlay" onClick={onClose}>
      <div
        className="cleanup-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="清理历史"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="card-header">
          <h2>清理历史</h2>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭清理对话框"
            title="关闭清理对话框"
            onClick={onClose}
          >
            <CloseIcon />
          </button>
        </div>

        {previewQuery.isPending && (
          <p className="meta" role="status">
            正在统计可清理对象…
          </p>
        )}
        <ErrorAlert error={previewQuery.error} prefix="无法读取清理预览：" />

        {preview !== undefined && (
          <>
            <p className="meta">
              可清理对象：{preview.objects.count} 个 · {formatBytes(preview.objects.bytes)}
            </p>
            {types.length > 0 ? (
              <ul className="cleanup-types">
                {types.map(([type, count]) => (
                  <li key={type}>
                    {CLEANUP_TYPE_LABELS[type] ?? '其他对象'}：{count}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="meta">没有可清理的对象。</p>
            )}

            <h3>不可达节点（{preview.commits.length}）</h3>
            {preview.commits.length === 0 ? (
              <p className="meta">没有不可达节点。</p>
            ) : (
              <ul className="cleanup-commits">
                {preview.commits.map((commit) => (
                  <li key={commit.sha}>
                    <span className="cleanup-commit-info">
                      <code>{commit.short}</code>
                      <span>{commit.subject}</span>
                      <span className="meta">{formatTime(commit.at)}</span>
                    </span>
                    <button
                      type="button"
                      className="icon-button"
                      aria-label="保留为线路"
                      disabled={reason !== null || cleanupBusy || runMutation.isSuccess}
                      title={reason ?? '从该节点创建并切换到新线路，使其不被回收'}
                      onClick={() => keepMutation.mutate(commit.sha)}
                    >
                      <BranchIcon />
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}

        {reason !== null && <p className="meta">{reason}</p>}
        <div className="actions">
          <button
            type="button"
            className="icon-button"
            aria-label="执行清理"
            disabled={
              reason !== null || !previewReady || cleanupBusy || runMutation.isSuccess
            }
            title={reason ?? '永久删除不可达对象'}
            onClick={onRun}
          >
            <TrashIcon />
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭清理对话框"
            title="关闭清理对话框"
            onClick={onClose}
          >
            <CloseIcon />
          </button>
        </div>
        {runMutation.data !== undefined && (
          <p className="meta" role="status">
            已清理 {runMutation.data.pruned_objects} 个对象，释放{' '}
            {formatBytes(runMutation.data.bytes_freed)}。
          </p>
        )}
        {runMutation.error !== null && (
          <p className="error" role="alert">
            {historyErrorMessage(runMutation.error)}
          </p>
        )}
        {keepMutation.error !== null && (
          <p className="error" role="alert">
            保留失败：{historyErrorMessage(keepMutation.error)}
          </p>
        )}
      </div>
    </div>
  )
}
