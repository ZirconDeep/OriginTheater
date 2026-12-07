/**
 * The pure side of plugin buttons on the story rounds and their argument forms.
 *
 * A button is a small state machine; an argument form is derived from the
 * JSON schema the plugin declared, and submits only the keys the author
 * actually filled in. Nothing here touches React or the network.
 */

import { ApiError, errorMessage, type PluginField, type PluginMedia } from '../api/client.ts'

/**
 * A button's progress. A token tells one run's events from a stale one's.
 * `remote` marks a run this page is not waiting for: the server says it is going.
 * `cancelError` says why the last cancel was refused; the run goes on either way.
 */
export type ButtonState =
  | { phase: 'idle' }
  | { phase: 'queued'; token?: number }
  | { phase: 'running'; token?: number; remote?: true; cancelError?: string }
  | { phase: 'done'; text: string | null }
  | { phase: 'cancelled'; text: string }
  | { phase: 'failed'; message: string }

export type ButtonEvent =
  /** The author clicked; the run waits in the queue. */
  | { type: 'queued'; token?: number }
  /** The request left the queue. */
  | { type: 'start'; token?: number }
  /** The server refused the request: the action is already going elsewhere. */
  | { type: 'remote'; token?: number }
  | { type: 'succeeded'; text: string | null; token?: number }
  | { type: 'failed'; message: string; token?: number }
  /** The request ended as cancelled, or a queued run was dropped before it left. */
  | { type: 'cancelled'; token?: number }
  /** The server took the cancel for a remote run. */
  | { type: 'cancelRequested'; token?: number }
  /** A cancel found nothing running. */
  | { type: 'notRunning'; token?: number }
  /** The server refused the cancel itself; the run is still going. */
  | { type: 'cancelFailed'; message: string; token?: number }
  | { type: 'reset' }

/** What a cancelled action leaves on the button. */
const CANCELLED = '操作已取消'
const CANCEL_REQUESTED = '已发送取消请求'

/** A run is being waited for, whether its request is this page's own or not. */
function isWaiting(state: ButtonState): state is { phase: 'queued' | 'running'; token?: number } {
  return state.phase === 'queued' || state.phase === 'running'
}

/** The run's request is this page's own: still queued here, or gone from here. */
function isLocalRun(state: ButtonState): state is { phase: 'queued' | 'running'; token?: number } {
  return state.phase === 'queued' || (state.phase === 'running' && state.remote !== true)
}

/** A state that waits, carrying the run's token only when there is one. */
function waiting(phase: 'queued' | 'running', token: number | undefined): ButtonState {
  return token === undefined ? { phase } : { phase, token }
}

export function reduceButton(state: ButtonState, event: ButtonEvent): ButtonState {
  // A stale event, from a run that is over, never touches the one being waited for.
  const token = 'token' in event ? event.token : undefined
  if (isWaiting(state) && token !== undefined && token !== state.token) {
    return state
  }
  switch (event.type) {
    case 'queued':
      return isWaiting(state) ? state : waiting('queued', token)
    case 'start':
      return state.phase === 'queued' ? waiting('running', state.token) : state
    // The token stays: it is what the run's own cancel will be answered with.
    case 'remote':
      return state.phase === 'running' && state.remote !== true ? { ...state, remote: true } : state
    // Only the request of a run this page started can report how the run went.
    case 'succeeded':
      return state.phase === 'running' && state.remote !== true ? { phase: 'done', text: event.text } : state
    case 'failed':
      return state.phase === 'running' && state.remote !== true ? { phase: 'failed', message: event.message } : state
    case 'cancelled':
      return isLocalRun(state) ? { phase: 'cancelled', text: CANCELLED } : state
    case 'cancelRequested':
      return state.phase === 'running' && state.remote === true
        ? { phase: 'cancelled', text: CANCEL_REQUESTED }
        : state
    case 'notRunning':
      return state.phase === 'running' && state.remote === true ? { phase: 'idle' } : state
    case 'cancelFailed':
      return state.phase === 'running' ? { ...state, cancelError: event.message } : state
    case 'reset':
      return { phase: 'idle' }
  }
}

/** The part of a JSON schema an argument form is built from. */
export type ArgumentSchema = {
  type?: string
  properties?: Record<string, ArgumentProperty>
  required?: string[]
}

export type ArgumentProperty = {
  type?: string
  title?: string
  description?: string
  default?: unknown
  enum?: ReadonlyArray<string>
}

export type ArgumentFieldKind = 'text' | 'number' | 'switch' | 'select'

export type ArgumentField = {
  key: string
  label: string
  description: string
  kind: ArgumentFieldKind
  integer: boolean
  required: boolean
  options: ReadonlyArray<string>
}

/** The form's fields, in the schema's order. */
export function argumentFields(schema: ArgumentSchema): ArgumentField[] {
  const required = new Set(schema.required ?? [])
  return Object.entries(schema.properties ?? {}).map(([key, property]) => ({
    key,
    label: property.title ?? key,
    description: property.description ?? '',
    kind: fieldKind(property),
    integer: property.type === 'integer',
    required: required.has(key),
    options: property.enum ?? [],
  }))
}

function fieldKind(property: ArgumentProperty): ArgumentFieldKind {
  if (property.enum !== undefined) {
    return 'select'
  }
  if (property.type === 'integer' || property.type === 'number') {
    return 'number'
  }
  if (property.type === 'boolean') {
    return 'switch'
  }
  return 'text'
}

/** Whether a button's schema asks for anything the author must fill in. */
export function hasArguments(schema: ArgumentSchema | null | undefined): boolean {
  return argumentFields(schema ?? {}).length > 0
}

/** A draft holding each declared default, and nothing for keys without one. */
export function initialDraft(schema: ArgumentSchema): Record<string, unknown> {
  const draft: Record<string, unknown> = {}
  for (const [key, property] of Object.entries(schema.properties ?? {})) {
    if (property.default !== undefined) {
      draft[key] = property.default
    }
  }
  return draft
}

const isEmpty = (value: unknown): boolean => value === undefined || value === null || value === ''

export type DraftSubmission = {
  /** Only declared keys whose value left its default; never an empty text. */
  arguments: Record<string, unknown>
  /** Required keys that are still empty; the form is not sent while any is. */
  missing: string[]
}

/** Turn what the author filled in into what the server receives. */
export function draftPayload(schema: ArgumentSchema, draft: Record<string, unknown>): DraftSubmission {
  const payload: Record<string, unknown> = {}
  const missing: string[] = []
  for (const field of argumentFields(schema)) {
    const value = draft[field.key]
    const fallback = schema.properties?.[field.key]?.default
    if (isEmpty(value)) {
      if (field.required) {
        missing.push(field.key)
      }
      continue
    }
    if (value !== fallback) {
      payload[field.key] = value
    }
  }
  return { arguments: payload, missing }
}

/** The server's refusal, told by its status and reason. */
function refused(error: unknown, status: number, reason: string): boolean {
  return error instanceof ApiError && error.status === status && error.details?.reason === reason
}

/** The run was asked to stop, and did. */
export function isCancelledAction(error: unknown): boolean {
  return refused(error, 409, 'cancelled')
}

/** The server is already running this action for a request this page is not waiting for. */
export function isRemoteRunning(error: unknown): boolean {
  return refused(error, 409, 'in_progress')
}

/** A cancel found nothing running: the action had ended by itself. */
export function isNotRunning(error: unknown): boolean {
  return refused(error, 404, 'not_running')
}

/** What an author reads when a plugin action fails, in plain words. */
export function pluginErrorMessage(error: unknown): string {
  if (error === null || error === undefined) {
    return ''
  }
  if (!(error instanceof ApiError)) {
    return errorMessage(error)
  }
  const reason = error.details?.reason
  const fields = error.details?.fields ?? []
  if (error.code === 'plugin_action_failed') {
    const message = error.details?.message
    return message ? `插件动作失败：${message}` : '插件动作失败'
  }
  if (error.code === 'invalid_request' && fields.length > 0) {
    return `插件拒绝了参数：${fields.map((field) => `${field.field}（${field.message}）`).join('；')}`
  }
  const missing = error.details?.missing ?? []
  switch (reason) {
    case 'not_configured':
      return `插件还没有配置好，缺少：${missing.length > 0 ? missing.join('、') : '必需的设置'}。请到「插件」设置页填写后再试`
    case 'busy':
      return '同时运行的按钮太多，请稍候再试'
    case 'plugin_not_running':
      return '插件没有在运行；打开它的开关后重启生效'
    case 'plugin_not_loaded':
      return '插件加载失败，请到「插件」设置页查看原因'
    case 'round_not_found':
      return '这一轮没有可以操作的正文'
    default:
      break
  }
  return errorMessage(error)
}

/**
 * Whether a setting field holds a secret, either by its own field type or by
 * appearing in the plugin's `secret_keys` declaration.
 */
export function isSecretField(
  field: Pick<PluginField, 'key' | 'type'>,
  secretKeys: ReadonlyArray<string> = [],
): boolean {
  return field.type === 'secret' || secretKeys.includes(field.key)
}

/**
 * What the settings form sends: its declared keys whose value changed, and a
 * secret only when the author typed a new one (an empty field keeps the stored
 * one). Clearing a number field sends `null` when a value was previously stored.
 * Keys the form does not declare, such as a component's own, are left alone.
 */
export function settingsPayload(
  fields: ReadonlyArray<Pick<PluginField, 'key' | 'type'>>,
  current: Record<string, unknown>,
  draft: Record<string, unknown>,
  secretKeys: ReadonlyArray<string> = [],
): Record<string, unknown> {
  const payload: Record<string, unknown> = {}
  for (const field of fields) {
    const value = draft[field.key]
    if (isSecretField(field, secretKeys)) {
      if (typeof value === 'string' && value !== '') {
        payload[field.key] = value
      }
      continue
    }
    if (value === null) {
      if (current[field.key] !== undefined && current[field.key] !== null) {
        payload[field.key] = null
      }
      continue
    }
    if (value !== undefined && value !== current[field.key]) {
      payload[field.key] = value
    }
  }
  return payload
}

/**
 * The body the settings form sends to PUT /api/plugins/{id}: the changed keys
 * under `settings`, the shape that endpoint takes. The flat record alone is
 * refused as unknown top-level keys.
 */
export function settingsUpdate(
  fields: ReadonlyArray<Pick<PluginField, 'key' | 'type'>>,
  current: Record<string, unknown>,
  draft: Record<string, unknown>,
  secretKeys: ReadonlyArray<string> = [],
): { settings: Record<string, unknown> } {
  return { settings: settingsPayload(fields, current, draft, secretKeys) }
}

export type RoundMediaGroup = {
  plugin: string
  media: PluginMedia[]
  pluginData: Record<string, unknown> | undefined
}

/**
 * Group a round's media files and opaque plugin metadata by plugin id, keeping
 * first-seen order (media entries first, then metadata-only plugins).
 */
export function groupRoundMedia(
  media: ReadonlyArray<PluginMedia>,
  pluginData?: Readonly<Record<string, Record<string, unknown>>>,
): RoundMediaGroup[] {
  const groups = new Map<string, RoundMediaGroup>()
  for (const item of media) {
    let group = groups.get(item.plugin)
    if (group === undefined) {
      group = { plugin: item.plugin, media: [], pluginData: pluginData?.[item.plugin] }
      groups.set(item.plugin, group)
    }
    group.media.push(item)
  }
  for (const [plugin, data] of Object.entries(pluginData ?? {})) {
    if (!groups.has(plugin)) {
      groups.set(plugin, { plugin, media: [], pluginData: data })
    }
  }
  return Array.from(groups.values())
}
