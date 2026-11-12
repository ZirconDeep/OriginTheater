import {
  ApiError,
  errorMessage,
  type CredentialsModelsResult,
  type CredentialsPayload,
  type ProfilePayload,
  type ValidationField,
} from '../api/client.ts'

export type Draft = {
  name: string
  baseUrl: string
  model: string
  apiKey: string
  clearKey: boolean
  timeout: string
  retries: string
}

export const EMPTY_DRAFT: Draft = {
  name: '',
  baseUrl: '',
  model: '',
  apiKey: '',
  clearKey: false,
  timeout: '300',
  retries: '2',
}

export const CAUSE_HINTS: Record<string, string> = {
  auth: '认证失败：请检查密钥是否正确',
  rate_limit: '请求过于频繁：请稍后重试',
  timeout: '连接超时：请确认模型服务负载，或适当提高超时时间',
  connection: '无法连接：请检查端点地址，以及模型服务是否已启动',
  server: '模型服务出错：请查看服务端日志后重试',
  response:
    '端点返回了错误响应：请确认地址指向兼容的聊天接口；该端点可能不提供模型列表，生成仍可能可用',
  protocol: '返回内容无法解析：请确认端点兼容聊天补全接口',
}

export const MODEL_LIST_HINTS: Record<string, string> = {
  auth: '认证失败：请检查密钥；仍可手动填写模型名',
  rate_limit: '请求过于频繁：请稍后重试；仍可手动填写模型名',
  timeout: '连接超时：请检查端点或稍后重试；仍可手动填写模型名',
  connection: '无法连接：请检查端点地址与服务状态；仍可手动填写模型名',
  server: '模型服务出错：请稍后重试；仍可手动填写模型名',
  response: '端点可能不提供模型列表；可手动填写模型名，生成仍可能可用',
  protocol: '端点返回的内容不是模型列表；可手动填写模型名，生成仍可能可用',
}

const FIELD_HINTS: Record<string, string> = {
  active: '「使用中」必须指向一个已存在的配置',
  base_url: '端点地址无效：必须以 http:// 或 https:// 开头，不能包含用户名、查询串或锚点',
  model: '模型名不能为空',
  timeout_seconds: '超时必须是 1 到 3600 之间的秒数',
  max_retries: '重试次数必须是 0 到 10 之间的整数',
}

export function fieldHint(field: string): string {
  const key = field.split('.').pop() ?? field
  return FIELD_HINTS[key] ?? '该字段填写不合法'
}

export function draftFrom(name: string, profile: ProfilePayload): Draft {
  return {
    name,
    baseUrl: profile.base_url,
    model: profile.model,
    apiKey: '',
    clearKey: false,
    timeout: String(profile.timeout_seconds),
    retries: String(profile.max_retries),
  }
}

export function defaultSelection(data: CredentialsPayload | undefined): string | null {
  if (!data) {
    return null
  }
  const names = Object.keys(data.profiles ?? {})
  if (names.length === 0) {
    return null
  }
  return data.active && data.profiles?.[data.active] ? data.active : names[0]
}

export function modelCacheKey(name: string | null, baseUrl: string): string {
  return `${name ?? ''}\u0000${baseUrl.trim().replace(/\/+$/, '')}`
}

export type ModelListEntry =
  | { kind: 'result'; result: CredentialsModelsResult; source: 'auto' | 'manual' }
  | { kind: 'error'; error: unknown; source: 'auto' | 'manual' }

export function apiFields(error: unknown): ValidationField[] {
  if (error instanceof ApiError && error.details) {
    return error.details.fields ?? []
  }
  return []
}

/** A summary for settings failures; raw codes stay in small print only. */
export function settingsError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status >= 500) {
      return '服务器内部错误，请稍后重试'
    }
    return error.message
  }
  return errorMessage(error)
}
