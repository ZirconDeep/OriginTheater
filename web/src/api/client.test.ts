import assert from 'node:assert/strict'
import test from 'node:test'

import {
  ApiError,
  api,
  apiErrorDetails,
  errorDetails,
  errorMessage,
  historyErrorMessage,
  queryKeys,
} from './client.ts'

test('errorDetails parses object details including missing keys', () => {
  assert.deepEqual(errorDetails({ reason: 'pending', paths: ['a.md'] }), {
    reason: 'pending',
    paths: ['a.md'],
  })
  assert.deepEqual(errorDetails({ missing: ['api_key'] }), {
    missing: ['api_key'],
  })
  assert.equal(errorDetails({}), null)
  assert.equal(errorDetails(null), null)
})

test('errorDetails parses FastAPI 422 validation error arrays', () => {
  const parsed = errorDetails([
    { loc: ['body', 'system', 0, 'name'], msg: 'String should have at least 1 character' },
    { loc: ['query', 'limit'], msg: 'Input should be greater than 0' },
  ])
  assert.deepEqual(parsed, {
    fields: [
      { field: 'system.0.name', message: 'String should have at least 1 character' },
      { field: 'query.limit', message: 'Input should be greater than 0' },
    ],
  })
  assert.equal(errorDetails([]), null)
})

test('apiErrorDetails returns details only for ApiError instances', () => {
  const err = new ApiError(409, { code: 'conflict', message: 'busy' }, { reason: 'generating' })
  assert.deepEqual(apiErrorDetails(err), { reason: 'generating' })
  assert.equal(apiErrorDetails(new Error('plain')), null)
})

test('errorMessage and historyErrorMessage format known errors cleanly', () => {
  const apiErr = new ApiError(
    409,
    { code: 'conflict', message: 'pending' },
    { reason: 'workspace_dirty' },
  )
  assert.equal(errorMessage(apiErr), 'pending（conflict）')
  assert.equal(historyErrorMessage(apiErr), '工作区有未提交的手动修改，请前往「世界状态」提交或放弃')
  assert.equal(errorMessage(new Error('boom')), 'boom')
  assert.equal(errorMessage('other'), '未知错误')
})

test('player-action draft has its own read/save endpoint, never /generations', async () => {
  const calls: Array<{ url: string; method: string; body: unknown }> = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? 'GET',
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    })
    const text = init?.method === 'PUT' ? '新行动' : '旧行动'
    return new Response(JSON.stringify({ text }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }) as typeof fetch
  try {
    assert.deepEqual(await api.getPlayerAction('世界/1'), { text: '旧行动' })
    assert.deepEqual(await api.savePlayerAction('世界/1', '新行动'), { text: '新行动' })
    const path = '/api/worlds/%E4%B8%96%E7%95%8C%2F1/player-action'
    assert.deepEqual(calls, [
      { url: path, method: 'GET', body: undefined },
      { url: path, method: 'PUT', body: { text: '新行动' } },
    ])
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('prompt preview is keyed and requested by world, without an entry selector', async () => {
  assert.deepEqual(queryKeys.promptPreview('world-1', '#node-1'), [
    'prompt-preview',
    'world-1',
    '#node-1',
  ])
  assert.deepEqual(queryKeys.promptPreview(null, '#group:history'), [
    'prompt-preview',
    'none',
    '#group:history',
  ])

  const calls: Array<{ url: string; body: unknown }> = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
    })
    return new Response(JSON.stringify({ messages: [] }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }) as typeof fetch
  try {
    await api.previewPrompts({ world_id: 'world-1', include_group: 'history' })
    assert.deepEqual(calls, [
      {
        url: '/api/prompts/preview',
        body: { world_id: 'world-1', include_group: 'history' },
      },
    ])
    assert.equal('entry' in (calls[0].body as Record<string, unknown>), false)
  } finally {
    globalThis.fetch = originalFetch
  }
})
