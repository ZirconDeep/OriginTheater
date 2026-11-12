import assert from 'node:assert/strict'
import test from 'node:test'

import {
  ApiError,
  apiErrorDetails,
  errorDetails,
  errorMessage,
  historyErrorMessage,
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
  assert.equal(historyErrorMessage(apiErr), '工作区有未提交改动，请先手动处理后再试')
  assert.equal(errorMessage(new Error('boom')), 'boom')
  assert.equal(errorMessage('other'), '未知错误')
})
