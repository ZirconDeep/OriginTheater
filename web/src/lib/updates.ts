import {
  ApiError,
  type UpdateProgress,
  type UpdateResult,
  type UpdateStatus,
} from '../api/client.ts'

export const RESTART_TIMEOUT_MS = 90_000
export const COMMIT_GRACE_MS = 4_000

const PHASE_LABELS: Record<UpdateStatus['phase'], string> = {
  idle: '空闲',
  checking: '正在检查新版本…',
  downloading: '正在下载发行包…',
  verifying: '正在校验 SHA-256…',
  extracting: '正在解压并验证文件…',
  ready: '更新已就绪',
  restarting: '正在重启并应用更新…',
  error: '更新准备失败',
}

const UPDATE_REASON_MESSAGES: Record<string, string> = {
  source_mode: '当前为源码模式，不支持应用内覆盖升级，请使用 git pull 更新代码',
  update_in_progress: '当前已有更新任务正在进行，请稍候',
  no_update_available: '没有可下载的新版本，请先检查更新',
  asset_missing: '该版本未提供适用于当前平台的发行包',
  checksums_missing: '该版本缺少 SHA256SUMS.txt 校验文件，已拒绝下载',
  no_staged_update: '没有已就绪的暂存更新，请先下载更新',
  busy: '当前有正在进行的生成或插件任务，请等待完成或取消后再重启升级',
  update_restarting: '服务正在重启并应用更新',
}

export function phaseLabel(phase: UpdateStatus['phase']): string {
  return PHASE_LABELS[phase]
}

export function isActiveUpdatePhase(phase: UpdateStatus['phase']): boolean {
  return (
    phase === 'checking' ||
    phase === 'downloading' ||
    phase === 'verifying' ||
    phase === 'extracting'
  )
}

export function installModeLabel(mode: UpdateStatus['install_mode'], supervised: boolean): string {
  if (mode === 'source') {
    return '源码模式（不支持应用内覆盖升级，请用 git pull 更新）'
  }
  return supervised
    ? '预构建发行包（由启动脚本托管，支持网页内一键重启应用）'
    : '预构建发行包（手动启动，暂存后需通过启动脚本重启完成应用）'
}

export function describeUpdateResult(result: UpdateResult): { headline: string; ok: boolean } {
  switch (result.status) {
    case 'applied':
      return {
        headline: `已成功从 v${result.from_version} 升级到 v${result.to_version}。`,
        ok: true,
      }
    case 'rolled_back':
      return {
        headline: `升级到 v${result.to_version} 失败，已自动回滚到 v${result.from_version}。`,
        ok: false,
      }
    case 'failed':
      return {
        headline: `升级到 v${result.to_version} 失败（未完成自动回滚），请检查日志或在需要时重新解压发行包并保留 data/ 目录。`,
        ok: false,
      }
  }
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) {
    return '0 B'
  }
  if (bytes < 1024) {
    return `${Math.round(bytes)} B`
  }
  const kb = bytes / 1024
  if (kb < 1024) {
    return `${kb.toFixed(1)} KB`
  }
  const mb = kb / 1024
  if (mb < 1024) {
    return `${mb.toFixed(1)} MB`
  }
  return `${(mb / 1024).toFixed(2)} GB`
}

export function progressPercent(progress: UpdateProgress | null | undefined): number | null {
  if (!progress || !progress.total_bytes || progress.total_bytes <= 0) {
    return null
  }
  const ratio = Math.min(1, Math.max(0, progress.bytes_downloaded / progress.total_bytes))
  return Math.round(ratio * 100)
}

export function updateErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const reason = error.details?.reason
    if (reason !== undefined && reason in UPDATE_REASON_MESSAGES) {
      return UPDATE_REASON_MESSAGES[reason]
    }
    return error.message
  }
  if (error instanceof Error) {
    return error.message
  }
  return '未知错误'
}

export type RestartWaitState =
  | {
      phase: 'waiting'
      targetVersion: string
      sawDisconnect: boolean
      newVersionSeenAtMs: number | null
      elapsedMs: number
    }
  | { phase: 'reloaded'; version: string }
  | { phase: 'rolled_back'; version: string; status: UpdateStatus }
  | { phase: 'timed_out' }

export type RestartPollEvent =
  | { type: 'status'; status: UpdateStatus; elapsedMs: number }
  | { type: 'unreachable'; elapsedMs: number }

export function startRestartWait(targetVersion: string): RestartWaitState {
  return {
    phase: 'waiting',
    targetVersion,
    sawDisconnect: false,
    newVersionSeenAtMs: null,
    elapsedMs: 0,
  }
}

/**
 * Pure state machine for polling ``GET /api/updates`` while the launcher swaps
 * files and restarts the server.
 *
 * - While ``status.phase === 'restarting'``, the pre-shutdown process is still
 *   exiting.
 * - Once ``current_version === targetVersion``, waits briefly (up to
 *   ``commitGraceMs``) for the launcher's ``--commit`` to record
 *   ``last_result.status === 'applied'`` before reloading the SPA.
 * - Any freshly booted process with ``phase !== 'restarting'`` and
 *   ``current_version !== targetVersion`` is detected immediately as a
 *   rollback/failed apply even if it restarted faster than one poll interval.
 */
export function reduceRestartPoll(
  state: RestartWaitState,
  event: RestartPollEvent,
  timeoutMs: number = RESTART_TIMEOUT_MS,
  commitGraceMs: number = COMMIT_GRACE_MS,
): RestartWaitState {
  if (state.phase !== 'waiting') {
    return state
  }
  if (event.type === 'unreachable') {
    if (event.elapsedMs >= timeoutMs) {
      return { phase: 'timed_out' }
    }
    return { ...state, sawDisconnect: true, elapsedMs: event.elapsedMs }
  }

  const { status, elapsedMs } = event
  if (status.phase === 'restarting') {
    if (elapsedMs >= timeoutMs) {
      return { phase: 'timed_out' }
    }
    return { ...state, elapsedMs }
  }

  if (status.current_version === state.targetVersion) {
    const committed =
      status.last_result?.status === 'applied' &&
      status.last_result.to_version === state.targetVersion
    if (committed) {
      return { phase: 'reloaded', version: status.current_version }
    }
    const firstSeen = state.newVersionSeenAtMs ?? elapsedMs
    if (elapsedMs - firstSeen >= commitGraceMs || elapsedMs >= timeoutMs) {
      return { phase: 'reloaded', version: status.current_version }
    }
    return { ...state, newVersionSeenAtMs: firstSeen, elapsedMs }
  }

  return {
    phase: 'rolled_back',
    version: status.current_version,
    status,
  }
}
