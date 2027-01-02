import assert from 'node:assert/strict'
import test from 'node:test'

import { ApiError, type UpdateStatus } from '../api/client.ts'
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
} from './updates.ts'

function sampleStatus(overrides: Partial<UpdateStatus> = {}): UpdateStatus {
  return {
    current_version: '0.1.0',
    install_mode: 'prebuilt',
    supervised: true,
    phase: 'idle',
    update_available: false,
    checked_at: null,
    check_notice: null,
    latest: null,
    staged: null,
    progress: null,
    error: null,
    last_result: null,
    ...overrides,
  }
}

test('formatBytes formats bytes, KB, MB and GB cleanly', () => {
  assert.equal(formatBytes(0), '0 B')
  assert.equal(formatBytes(512), '512 B')
  assert.equal(formatBytes(1536), '1.5 KB')
  assert.equal(formatBytes(2.5 * 1024 * 1024), '2.5 MB')
  assert.equal(formatBytes(1.5 * 1024 * 1024 * 1024), '1.50 GB')
})

test('progressPercent clamps and handles unknown or zero totals', () => {
  assert.equal(progressPercent(null), null)
  assert.equal(progressPercent({ bytes_downloaded: 100, total_bytes: null }), null)
  assert.equal(progressPercent({ bytes_downloaded: 100, total_bytes: 0 }), null)
  assert.equal(progressPercent({ bytes_downloaded: 50, total_bytes: 200 }), 25)
  assert.equal(progressPercent({ bytes_downloaded: 300, total_bytes: 200 }), 100)
})

test('phase helpers identify active vs settled phases and labels', () => {
  assert.equal(isActiveUpdatePhase('idle'), false)
  assert.equal(isActiveUpdatePhase('ready'), false)
  assert.equal(isActiveUpdatePhase('restarting'), false)
  assert.equal(isActiveUpdatePhase('error'), false)
  assert.equal(isActiveUpdatePhase('checking'), true)
  assert.equal(isActiveUpdatePhase('downloading'), true)
  assert.equal(isActiveUpdatePhase('verifying'), true)
  assert.equal(isActiveUpdatePhase('extracting'), true)
  assert.match(phaseLabel('ready'), /就绪/)
  assert.match(installModeLabel('source', false), /源码模式/)
  assert.match(installModeLabel('prebuilt', true), /启动脚本托管/)
  assert.match(installModeLabel('prebuilt', false), /手动启动/)
})

test('describeUpdateResult distinguishes applied, rolled_back, and failed', () => {
  const applied = describeUpdateResult({
    status: 'applied',
    from_version: '0.1.0',
    to_version: '0.2.0',
    error: null,
    at: '2027-01-02T00:00:00Z',
  })
  assert.equal(applied.ok, true)
  assert.match(applied.headline, /已成功从 v0\.1\.0 升级到 v0\.2\.0/)

  const rolledBack = describeUpdateResult({
    status: 'rolled_back',
    from_version: '0.1.0',
    to_version: '0.2.0',
    error: 'boom',
    at: '2027-01-02T00:00:00Z',
  })
  assert.equal(rolledBack.ok, false)
  assert.match(rolledBack.headline, /已自动回滚到 v0\.1\.0/)

  const failed = describeUpdateResult({
    status: 'failed',
    from_version: '0.1.0',
    to_version: '0.2.0',
    error: 'rollback error',
    at: '2027-01-02T00:00:00Z',
  })
  assert.equal(failed.ok, false)
  assert.match(failed.headline, /未完成自动回滚/)
  assert.doesNotMatch(failed.headline, /已自动回滚/)
})

test('updateErrorMessage maps conflict reasons to Chinese explanations', () => {
  const busy = new ApiError(409, { code: 'conflict', message: 'busy' }, { reason: 'busy' })
  assert.match(updateErrorMessage(busy), /生成或插件任务/)

  const source = new ApiError(409, { code: 'conflict', message: 'src' }, { reason: 'source_mode' })
  assert.match(updateErrorMessage(source), /git pull/)

  const plain = new ApiError(502, { code: 'update_failed', message: '网络超时' })
  assert.equal(updateErrorMessage(plain), '网络超时')
})

test('reduceRestartPoll waits for pre-shutdown restarting and reloads once committed', () => {
  let state = startRestartWait('0.2.0')
  // Old server still shutting down reports phase='restarting'.
  state = reduceRestartPoll(state, {
    type: 'status',
    status: sampleStatus({ current_version: '0.1.0', phase: 'restarting' }),
    elapsedMs: 1000,
  })
  assert.equal(state.phase, 'waiting')

  // Server drops while launcher swaps files and runs uv sync.
  state = reduceRestartPoll(state, { type: 'unreachable', elapsedMs: 2000 })
  assert.equal(state.phase, 'waiting')
  assert.equal(state.sawDisconnect, true)

  // New server is up before --commit finishes writing last_result.json.
  state = reduceRestartPoll(state, {
    type: 'status',
    status: sampleStatus({ current_version: '0.2.0', phase: 'idle', last_result: null }),
    elapsedMs: 5000,
  })
  assert.equal(state.phase, 'waiting')
  assert.equal(state.newVersionSeenAtMs, 5000)

  // Launcher finishes --commit; reloads immediately.
  state = reduceRestartPoll(state, {
    type: 'status',
    status: sampleStatus({
      current_version: '0.2.0',
      phase: 'idle',
      last_result: {
        status: 'applied',
        from_version: '0.1.0',
        to_version: '0.2.0',
        error: null,
        at: '2027-01-02T00:00:00Z',
      },
    }),
    elapsedMs: 6000,
  })
  assert.deepEqual(state, { phase: 'reloaded', version: '0.2.0' })

  // Terminal states ignore further events.
  assert.deepEqual(
    reduceRestartPoll(state, { type: 'unreachable', elapsedMs: 99_000 }),
    { phase: 'reloaded', version: '0.2.0' },
  )
})

test('reduceRestartPoll reloads after commit grace window even without last_result', () => {
  let state = startRestartWait('0.2.0')
  state = reduceRestartPoll(
    state,
    { type: 'status', status: sampleStatus({ current_version: '0.2.0' }), elapsedMs: 3000 },
    90_000,
    4000,
  )
  assert.equal(state.phase, 'waiting')
  state = reduceRestartPoll(
    state,
    { type: 'status', status: sampleStatus({ current_version: '0.2.0' }), elapsedMs: 7000 },
    90_000,
    4000,
  )
  assert.deepEqual(state, { phase: 'reloaded', version: '0.2.0' })
})

test('reduceRestartPoll detects fast rollback immediately even without sawDisconnect', () => {
  const rolledBack = sampleStatus({
    current_version: '0.1.0',
    phase: 'idle',
    last_result: {
      status: 'rolled_back',
      from_version: '0.1.0',
      to_version: '0.2.0',
      error: 'uv sync failed',
      at: '2027-01-02T00:00:00Z',
    },
  })
  const state = reduceRestartPoll(startRestartWait('0.2.0'), {
    type: 'status',
    status: rolledBack,
    elapsedMs: 1000,
  })
  assert.deepEqual(state, {
    phase: 'rolled_back',
    version: '0.1.0',
    status: rolledBack,
  })
})

test('reduceRestartPoll times out on prolonged unreachable or stuck restarting', () => {
  const timedOutUnreachable = reduceRestartPoll(
    startRestartWait('0.2.0'),
    { type: 'unreachable', elapsedMs: 90_000 },
    90_000,
  )
  assert.deepEqual(timedOutUnreachable, { phase: 'timed_out' })

  const timedOutStuck = reduceRestartPoll(
    startRestartWait('0.2.0'),
    {
      type: 'status',
      status: sampleStatus({ current_version: '0.1.0', phase: 'restarting' }),
      elapsedMs: 90_000,
    },
    90_000,
  )
  assert.deepEqual(timedOutStuck, { phase: 'timed_out' })
})
