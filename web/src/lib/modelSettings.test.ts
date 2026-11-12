import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { ApiError, type ProfilePayload } from '../api/client.ts'
import {
  CAUSE_HINTS,
  EMPTY_DRAFT,
  MODEL_LIST_HINTS,
  apiFields,
  defaultSelection,
  draftFrom,
  fieldHint,
  modelCacheKey,
  settingsError,
} from './modelSettings.ts'

describe('modelSettings', () => {
  it('exposes expected empty draft defaults and hint maps', () => {
    assert.deepEqual(EMPTY_DRAFT, {
      name: '',
      baseUrl: '',
      model: '',
      apiKey: '',
      clearKey: false,
      timeout: '300',
      retries: '2',
    })
    assert.ok(CAUSE_HINTS.auth)
    assert.ok(MODEL_LIST_HINTS.connection)
  })

  it('maps known nested and plain field names and falls back for unknown fields', () => {
    assert.equal(fieldHint('profiles.local.base_url'), fieldHint('base_url'))
    assert.match(fieldHint('profiles.local.timeout_seconds'), /1 到 3600/)
    assert.match(fieldHint('max_retries'), /0 到 10/)
    assert.match(fieldHint('model'), /不能为空/)
    assert.match(fieldHint('active'), /使用中/)
    assert.equal(fieldHint('profiles.local.unknown'), '该字段填写不合法')
  })

  it('builds a draft from a profile without copying api keys', () => {
    const profile: ProfilePayload = {
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      api_key_set: true,
      api_key_hint: '1234',
      timeout_seconds: 120,
      max_retries: 3,
    }
    assert.deepEqual(draftFrom('ollama', profile), {
      name: 'ollama',
      baseUrl: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      apiKey: '',
      clearKey: false,
      timeout: '120',
      retries: '3',
    })
  })

  it('selects active profile when present, otherwise falls back to first or null', () => {
    const baseProfile: ProfilePayload = {
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'm1',
      api_key_set: false,
      api_key_hint: '',
      timeout_seconds: 60,
      max_retries: 1,
    }
    assert.equal(defaultSelection(undefined), null)
    assert.equal(defaultSelection({ valid: true, active: 'missing', profiles: {} }), null)
    assert.equal(
      defaultSelection({
        valid: true,
        active: 'second',
        profiles: { first: baseProfile, second: baseProfile },
      }),
      'second',
    )
    assert.equal(
      defaultSelection({
        valid: true,
        active: 'stale',
        profiles: { first: baseProfile, second: baseProfile },
      }),
      'first',
    )
  })

  it('normalizes modelCacheKey by trimming whitespace and trailing slashes', () => {
    assert.equal(
      modelCacheKey('ollama', '  http://127.0.0.1:11434/v1/// '),
      'ollama\u0000http://127.0.0.1:11434/v1',
    )
    assert.equal(modelCacheKey(null, 'https://example.com/v1/'), '\u0000https://example.com/v1')
  })

  it('extracts validation fields from ApiError only', () => {
    const fields = [{ field: 'base_url', message: 'invalid' }]
    assert.deepEqual(
      apiFields(new ApiError(422, { code: 'invalid_request', message: 'bad' }, { fields })),
      fields,
    )
    assert.deepEqual(apiFields(new ApiError(400, { code: 'bad', message: 'bad' })), [])
    assert.deepEqual(apiFields(new Error('plain')), [])
  })

  it('formats settings errors without masking backend messages', () => {
    assert.equal(
      settingsError(new ApiError(0, { code: 'network_error', message: '网络断开' })),
      '网络断开',
    )
    assert.equal(
      settingsError(new ApiError(422, { code: 'invalid_request', message: 'bad' })),
      'bad',
    )
    assert.equal(
      settingsError(new ApiError(502, { code: 'model_error', message: 'boom' })),
      '服务器内部错误，请稍后重试',
    )
    assert.equal(
      settingsError(new ApiError(409, { code: 'conflict', message: 'busy' })),
      'busy',
    )
    assert.equal(settingsError(new Error('plain failure')), 'plain failure')
  })
})
