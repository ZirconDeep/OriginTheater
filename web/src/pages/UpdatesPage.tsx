import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import { ApiError, api, queryKeys, type UpdateStatus } from '../api/client'
import {
  describeUpdateResult,
  formatBytes,
  installModeLabel,
  isActiveUpdatePhase,
  phaseLabel,
  progressPercent,
  reduceRestartPoll,
  startRestartWait,
  updateErrorMessage,
  type RestartWaitState,
} from '../lib/updates'

const STAGE_POLL_MS = 400
const RESTART_INITIAL_DELAY_MS = 1000
const RESTART_POLL_MS = 1000
const RESTART_REQUEST_TIMEOUT_MS = 5000

function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return '尚未检查'
  }
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) {
    return iso
  }
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function UpdatesPage() {
  const queryClient = useQueryClient()
  const [restartWait, setRestartWait] = useState<RestartWaitState | null>(null)
  const [actionError, setActionError] = useState<unknown>(null)

  const statusQuery = useQuery({
    queryKey: queryKeys.updates,
    queryFn: ({ signal }) => api.updates(signal),
    refetchOnWindowFocus: restartWait?.phase !== 'waiting',
    refetchOnReconnect: restartWait?.phase !== 'waiting',
    refetchInterval: (query) => {
      const phase = query.state.data?.phase
      return phase && isActiveUpdatePhase(phase) ? STAGE_POLL_MS : false
    },
  })

  const status = statusQuery.data

  const setStatus = (next: UpdateStatus) => {
    queryClient.setQueryData(queryKeys.updates, next)
  }

  const handleMutationError = (err: unknown) => {
    setActionError(err)
    if (err instanceof ApiError && err.status === 409) {
      queryClient.invalidateQueries({ queryKey: queryKeys.updates })
    }
  }

  const checkMutation = useMutation({
    mutationFn: () => api.checkUpdates(),
    onMutate: async () => {
      setActionError(null)
      await queryClient.cancelQueries({ queryKey: queryKeys.updates })
    },
    onSuccess: (next) => setStatus(next),
    onError: handleMutationError,
  })

  const stageMutation = useMutation({
    mutationFn: () => api.stageUpdate(),
    onMutate: async () => {
      setActionError(null)
      await queryClient.cancelQueries({ queryKey: queryKeys.updates })
    },
    onSuccess: (next) => setStatus(next),
    onError: handleMutationError,
  })

  const cancelMutation = useMutation({
    mutationFn: () => api.cancelStageUpdate(),
    onMutate: async () => {
      setActionError(null)
      await queryClient.cancelQueries({ queryKey: queryKeys.updates })
    },
    onSuccess: (next) => setStatus(next),
    onError: handleMutationError,
  })

  const applyMutation = useMutation({
    mutationFn: () => api.applyUpdate(),
    onMutate: async () => {
      setActionError(null)
      await queryClient.cancelQueries({ queryKey: queryKeys.updates })
    },
    onSuccess: (result) => {
      if (result.restarting) {
        queryClient.setQueryData<UpdateStatus | undefined>(queryKeys.updates, (prev) =>
          prev
            ? {
                ...prev,
                phase: 'restarting',
                staged: prev.staged ? { ...prev.staged, apply_requested: true } : prev.staged,
              }
            : prev,
        )
        setRestartWait(startRestartWait(result.target_version))
      } else {
        queryClient.invalidateQueries({ queryKey: queryKeys.updates })
      }
    },
    onError: handleMutationError,
  })

  const dismissMutation = useMutation({
    mutationFn: () => api.dismissUpdateResult(),
    onMutate: async () => {
      setActionError(null)
      await queryClient.cancelQueries({ queryKey: queryKeys.updates })
    },
    onSuccess: (next) => setStatus(next),
    onError: handleMutationError,
  })

  const effectiveRestartWait: RestartWaitState | null =
    restartWait ??
    (status?.phase === 'restarting' && status.staged
      ? startRestartWait(status.staged.version)
      : null)

  const waitingForRestart = effectiveRestartWait?.phase === 'waiting'
  const waitingTargetVersion =
    effectiveRestartWait?.phase === 'waiting' ? effectiveRestartWait.targetVersion : null

  // Poll GET /api/updates while waiting for the launcher to swap and restart.
  useEffect(() => {
    if (!waitingForRestart || waitingTargetVersion === null) {
      return
    }
    let cancelled = false
    const startedAt = Date.now()
    let timer: ReturnType<typeof setTimeout> | null = null
    let inFlight: AbortController | null = null
    let currentState: RestartWaitState = startRestartWait(waitingTargetVersion)

    const poll = async () => {
      if (cancelled) {
        return
      }
      const elapsedMs = Date.now() - startedAt
      const controller = new AbortController()
      inFlight = controller
      const reqTimeout = setTimeout(() => controller.abort(), RESTART_REQUEST_TIMEOUT_MS)
      try {
        const nextStatus = await api.updates(controller.signal)
        if (cancelled) {
          return
        }
        currentState = reduceRestartPoll(currentState, {
          type: 'status',
          status: nextStatus,
          elapsedMs,
        })
      } catch {
        if (cancelled) {
          return
        }
        currentState = reduceRestartPoll(currentState, {
          type: 'unreachable',
          elapsedMs,
        })
      } finally {
        clearTimeout(reqTimeout)
        if (inFlight === controller) {
          inFlight = null
        }
      }
      if (cancelled) {
        return
      }
      if (currentState.phase === 'reloaded') {
        setRestartWait(currentState)
        window.location.reload()
        return
      }
      if (currentState.phase === 'rolled_back') {
        queryClient.setQueryData(queryKeys.updates, currentState.status)
        setRestartWait(null)
        return
      }
      setRestartWait(currentState)
      if (currentState.phase === 'waiting') {
        timer = setTimeout(poll, RESTART_POLL_MS)
      }
    }

    timer = setTimeout(poll, RESTART_INITIAL_DELAY_MS)
    return () => {
      cancelled = true
      if (timer !== null) {
        clearTimeout(timer)
      }
      if (inFlight !== null) {
        inFlight.abort()
      }
    }
  }, [waitingForRestart, waitingTargetVersion, queryClient])

  if (!status && statusQuery.isPending) {
    return (
      <p className="meta" role="status">
        正在读取版本信息…
      </p>
    )
  }

  if (!status) {
    return (
      <section className="settings-page updates-page">
        <div className="page-header">
          <h1>版本更新</h1>
        </div>
        <p className="error" role="alert">
          读取更新状态失败：{updateErrorMessage(statusQuery.error)}
        </p>
      </section>
    )
  }

  const busy =
    isActiveUpdatePhase(status.phase) ||
    status.phase === 'restarting' ||
    effectiveRestartWait !== null ||
    checkMutation.isPending ||
    stageMutation.isPending ||
    cancelMutation.isPending ||
    applyMutation.isPending

  const percent = progressPercent(status.progress)
  const latest = status.latest ?? null
  const staged = status.staged ?? null
  const lastResult = status.last_result ?? null
  const lastResultDisplay = lastResult !== null ? describeUpdateResult(lastResult) : null
  const stagedMatchesLatest =
    staged !== null && latest !== null && staged.version === latest.version
  const hasProgressTotal =
    status.progress?.total_bytes !== null &&
    status.progress?.total_bytes !== undefined &&
    status.progress.total_bytes > 0
  const releaseMetaText =
    latest === null
      ? ''
      : [
          latest.published_at ? `发布时间：${formatTimestamp(latest.published_at)}` : '',
          latest.asset_name
            ? `安装包：${latest.asset_name}${
                latest.asset_size ? `（${formatBytes(latest.asset_size)}）` : ''
              }`
            : '',
        ]
          .filter(Boolean)
          .join(' · ')

  return (
    <section className="settings-page updates-page" data-slot="updates-page">
      <div className="page-header">
        <h1>版本更新</h1>
      </div>

      {actionError !== null && (
        <div className="settings-test failed" role="alert">
          <p>{updateErrorMessage(actionError)}</p>
        </div>
      )}

      {lastResult !== null && lastResultDisplay !== null && (
        <div
          className={lastResultDisplay.ok ? 'settings-test ok' : 'settings-test failed'}
          role={lastResultDisplay.ok ? 'status' : 'alert'}
        >
          <div className="update-banner-row">
            <div className="update-banner-text">
              <p>{lastResultDisplay.headline}</p>
              {lastResult.error && <p className="meta">原因：{lastResult.error}</p>}
            </div>
            <button
              type="button"
              className="settings-mini update-banner-action"
              disabled={dismissMutation.isPending}
              onClick={() => dismissMutation.mutate()}
            >
              知道了
            </button>
          </div>
        </div>
      )}

      {effectiveRestartWait !== null && (
        <div className="settings-banner" role="status">
          {effectiveRestartWait.phase === 'waiting' && (
            <>
              <p>
                <strong>正在应用 v{effectiveRestartWait.targetVersion} 并重启服务…</strong>
              </p>
              <p className="meta">
                启动脚本正在替换程序文件并同步依赖，就绪后页面会自动刷新。你的世界存档、提示词预设与模型配置均保存在{' '}
                <code>data/</code> 中，不会受到影响。
              </p>
            </>
          )}
          {effectiveRestartWait.phase === 'reloaded' && (
            <p>
              <strong>新版本 v{effectiveRestartWait.version} 已就绪，正在刷新页面…</strong>
            </p>
          )}
          {effectiveRestartWait.phase === 'rolled_back' && (
            <p>
              <strong>已恢复到 v{effectiveRestartWait.version}，正在更新状态…</strong>
            </p>
          )}
          {effectiveRestartWait.phase === 'timed_out' && (
            <>
              <p>
                <strong>等待服务恢复超时</strong>
              </p>
              <p className="meta">
                请检查启动脚本终端窗口的输出；如果服务已启动，点击下方按钮手动刷新页面。
              </p>
              <button
                type="button"
                className="settings-mini"
                onClick={() => window.location.reload()}
              >
                刷新页面
              </button>
            </>
          )}
        </div>
      )}

      <div className="update-card">
        <div className="card-header">
          <h2>当前环境</h2>
          <span className="settings-tech">v{status.current_version}</span>
        </div>

        <dl className="update-meta-grid">
          <div>
            <dt>当前版本</dt>
            <dd>v{status.current_version}</dd>
          </div>
          <div>
            <dt>安装形态</dt>
            <dd>{installModeLabel(status.install_mode, status.supervised)}</dd>
          </div>
          <div>
            <dt>上次检查</dt>
            <dd>{formatTimestamp(status.checked_at)}</dd>
          </div>
          <div>
            <dt>当前状态</dt>
            <dd>{phaseLabel(status.phase)}</dd>
          </div>
        </dl>

        <div className="settings-actions">
          <button
            type="button"
            disabled={busy}
            onClick={() => checkMutation.mutate()}
          >
            {checkMutation.isPending || status.phase === 'checking' ? '检查中…' : '检查更新'}
          </button>
        </div>

        {status.check_notice && (
          <p className="meta" role="status">
            {status.check_notice}
          </p>
        )}

        {status.checked_at !== null && latest !== null && !status.update_available && (
          <p className="settings-saved" role="status">
            当前已是最新版本（v{status.current_version}）。
          </p>
        )}
      </div>

      {(status.phase === 'downloading' ||
        status.phase === 'verifying' ||
        status.phase === 'extracting') && (
        <div className="update-card">
          <div className="card-header">
            <h2 role="status">{phaseLabel(status.phase)}</h2>
            {percent !== null && <span className="settings-tech">{percent}%</span>}
          </div>
          {status.progress && (
            <div className="update-progress">
              <progress
                aria-label={phaseLabel(status.phase)}
                max={hasProgressTotal ? (status.progress.total_bytes ?? 100) : 100}
                value={hasProgressTotal ? status.progress.bytes_downloaded : undefined}
              />
              <span className="meta">
                {formatBytes(status.progress.bytes_downloaded)}
                {hasProgressTotal && status.progress.total_bytes
                  ? ` / ${formatBytes(status.progress.total_bytes)}`
                  : ''}
              </span>
            </div>
          )}
          <div className="settings-actions">
            <button
              type="button"
              className="settings-mini"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate()}
            >
              {cancelMutation.isPending
                ? '取消中…'
                : status.phase === 'downloading'
                  ? '取消下载'
                  : '取消'}
            </button>
          </div>
        </div>
      )}

      {status.phase === 'error' && status.error && (
        <div className="settings-test failed" role="alert">
          <p>下载或校验失败：{status.error}</p>
        </div>
      )}

      {status.phase === 'ready' && staged !== null && (
        <div className="update-card update-ready-card">
          <div className="card-header">
            <h2>新版本 v{staged.version} 已就绪</h2>
            <span className="settings-tech">
              {staged.asset_name} · SHA-256 {staged.sha256.slice(0, 12)}
            </span>
          </div>

          {staged.apply_requested && !status.supervised && (
            <div className="settings-banner" role="status">
              <p>
                <strong>已标记为下次启动时应用。</strong>
              </p>
              <p className="meta">
                当前服务不是通过启动脚本托管启动的。请先停止当前服务，再运行{' '}
                <code>start.bat</code>（Windows）或 <code>sh scripts/start.sh</code>（Linux / macOS），脚本会自动完成替换并启动 v{staged.version}。
              </p>
            </div>
          )}

          <div className="settings-actions">
            <button
              type="button"
              disabled={busy || (!status.supervised && staged.apply_requested)}
              onClick={() => applyMutation.mutate()}
            >
              {applyMutation.isPending
                ? status.supervised
                  ? '准备重启…'
                  : '标记中…'
                : status.supervised
                  ? `立即重启并应用 v${staged.version}`
                  : staged.apply_requested
                    ? `已标记为下次启动时应用 v${staged.version}`
                    : `标记为下次启动时应用 v${staged.version}`}
            </button>
            <button
              type="button"
              className="settings-mini"
              disabled={busy}
              onClick={() => cancelMutation.mutate()}
            >
              放弃已下载更新
            </button>
          </div>
        </div>
      )}

      {latest !== null && status.update_available && (
        <div className="update-card">
          <div className="card-header">
            <h2>
              发现新版本：{latest.name || latest.tag}{' '}
              <span className="settings-tech">{latest.tag}</span>
            </h2>
            {latest.html_url && (
              <a href={latest.html_url} target="_blank" rel="noopener noreferrer">
                在 GitHub 查看
              </a>
            )}
          </div>
          {releaseMetaText !== '' && <p className="meta">{releaseMetaText}</p>}

          {latest.notes.trim() !== '' && (
            <pre className="update-notes">{latest.notes.trim()}</pre>
          )}

          {status.install_mode === 'source' ? (
            <div className="settings-banner">
              <p>
                当前为源码模式，不支持应用内覆盖升级。请先执行 <code>git pull</code>{' '}
                拉取最新代码，再重新运行启动脚本。
              </p>
            </div>
          ) : !latest.downloadable ? (
            <div className="settings-banner">
              <p>该版本缺少当前平台适用的发行包或 SHA256SUMS.txt 校验文件，无法自动下载。</p>
            </div>
          ) : !stagedMatchesLatest ? (
            <div className="settings-actions">
              <button
                type="button"
                disabled={busy}
                onClick={() => stageMutation.mutate()}
              >
                {stageMutation.isPending ? '开始下载…' : `下载更新（v${latest.version}）`}
              </button>
            </div>
          ) : null}
        </div>
      )}
    </section>
  )
}
