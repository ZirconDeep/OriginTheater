import type { QueryClient } from '@tanstack/react-query'

import type { components } from './schema'

export type RunState = components['schemas']['RunStateResponse']
export type ChangeSetPayload = components['schemas']['ChangeSetPayload']
export type ChangeSetFilePayload = components['schemas']['ChangeSetFilePayload']
export type DirectorEvent = components['schemas']['DirectorEventPayload']
export type WorldTree = components['schemas']['WorldTreeResponse']
export type TreeConcept = components['schemas']['TreeConceptPayload']
export type ExternalRoots = components['schemas']['ExternalRootsResponse']
export type ManualChangesResponse = components['schemas']['ManualChangesResponse']
export type ManualChangeFile = components['schemas']['ManualChangeFilePayload']
export type WorldFileResponse = components['schemas']['WorldFileResponse']
export type CommitManualChangesResult = components['schemas']['CommitManualChangesResponse']
export type DiscardManualChangesResult = components['schemas']['DiscardManualChangesResponse']

export type HistoryResponse = components['schemas']['HistoryResponse']
export type GitHistoryNode = components['schemas']['HistoryNodePayload']
export type LinePayload = components['schemas']['BranchPayload']
export type HistoryActionResult = components['schemas']['HistoryActionResponse']
export type EditInputResult = components['schemas']['EditInputResponse']
export type BranchResult = components['schemas']['BranchResponse']
export type CleanupPreview = components['schemas']['CleanupPreviewResponse']
export type CleanupResult = components['schemas']['CleanupResultResponse']

export type Mode = components['schemas']['ModeRequest']['mode']
export type Trigger = components['schemas']['TriggerPayload']

export type CredentialsPayload = components['schemas']['CredentialsPayload']
export type ProfilePayload = components['schemas']['ProfilePayload']
export type ProfileUpdate = components['schemas']['ProfileUpdate']
export type CredentialsUpdate = components['schemas']['CredentialsUpdate']
export type CredentialsTestRequest = components['schemas']['CredentialsTestRequest']
export type CredentialsTestResult = components['schemas']['CredentialsTestResponse']
export type CredentialsModelsRequest = components['schemas']['CredentialsModelsRequest']
export type CredentialsModelsResult = components['schemas']['CredentialsModelsResponse']

export type PromptPresetPayload = components['schemas']['PromptPresetResponse']
export type PromptPresetUpdate = components['schemas']['PromptPreset-Input']
export type PromptPresetNode = components['schemas']['PresetNode-Input']
export type PromptPreviewRequest = components['schemas']['PromptPreviewRequest']
export type PromptPreviewResult = components['schemas']['PromptPreviewResponse']
/** The current round's uncommitted player-action draft (GET/PUT player-action). */
export type PlayerActionPayload = components['schemas']['PlayerActionResponse']
export type PlayerActionUpdate = components['schemas']['PlayerActionRequest']

export type PluginButton = components['schemas']['PluginButton']

/** A setting the host renders; every list is present (never undefined). */
export type PluginField = Omit<components['schemas']['PluginField'], 'options'> & { options: string[] }

/** One plugin as the pages use it: the server's item with every list the pages read present. */
export type PluginListItem = Omit<
  components['schemas']['PluginListItem'],
  'fields' | 'secret_keys' | 'settings' | 'buttons' | 'error'
> & {
  fields: PluginField[]
  secret_keys: string[]
  settings: Record<string, unknown>
  buttons: PluginButton[]
  error: string | null
}

export function normalizePlugin(raw: components['schemas']['PluginListItem']): PluginListItem {
  return {
    ...raw,
    fields: (raw.fields ?? []).map((field) => ({ ...field, options: field.options ?? [] })),
    secret_keys: raw.secret_keys ?? [],
    settings: raw.settings ?? {},
    buttons: raw.buttons ?? [],
    error: raw.error ?? null,
  }
}
export type PluginMedia = components['schemas']['PluginMedia']
export type PluginUpdate = components['schemas']['PluginUpdateRequest']
export type PluginActionResponse = components['schemas']['PluginActionResponse']

export type UpdateStatus = components['schemas']['UpdateStatusResponse']
export type UpdateRelease = components['schemas']['UpdateReleaseInfo']
export type UpdateStaged = components['schemas']['UpdateStagedInfo']
export type UpdateProgress = components['schemas']['UpdateProgress']
export type UpdateResult = components['schemas']['UpdateResultInfo']
export type UpdateApplyResult = components['schemas']['UpdateApplyResponse']

export type ThemeLayout = components['schemas']['ThemeLayoutPayload']
export type ExternalTheme = components['schemas']['ExternalThemePayload']
export type Appearance = components['schemas']['AppearancePayload']
export type AppearanceUpdate = components['schemas']['AppearanceUpdateRequest']
export type ThemesResponse = components['schemas']['ThemesResponse']

export type ValidationField = { field: string; message: string }

const FALLBACK_MESSAGES: Record<number, string> = {
  404: '请求的资源不存在',
  409: '请求与当前状态冲突',
  422: '请求内容不合法',
  500: '服务器内部错误',
  503: '模型服务不可用',
}

export type ErrorDetails = {
  reason?: string
  message?: string
  paths?: string[]
  fields?: ValidationField[]
  missing?: string[]
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details: ErrorDetails | null

  constructor(
    status: number,
    payload: { code: string; message: string },
    details: ErrorDetails | null = null,
  ) {
    super(payload.message)
    this.name = 'ApiError'
    this.status = status
    this.code = payload.code
    this.details = details
  }
}

export function apiErrorDetails(error: unknown): ErrorDetails | null {
  return error instanceof ApiError ? error.details : null
}

function isErrorPayload(
  value: unknown,
): value is { code: string; message: string; details?: unknown } {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const candidate = value as { code?: unknown; message?: unknown }
  return typeof candidate.code === 'string' && typeof candidate.message === 'string'
}

export function errorDetails(value: unknown): ErrorDetails | null {
  if (Array.isArray(value)) {
    const fields: ValidationField[] = []
    for (const entry of value) {
      if (typeof entry !== 'object' || entry === null) {
        continue
      }
      const item = entry as { loc?: unknown; msg?: unknown }
      if (typeof item.msg !== 'string') {
        continue
      }
      const rawLoc = Array.isArray(item.loc)
        ? item.loc.filter((part): part is string | number => typeof part === 'string' || typeof part === 'number')
        : []
      const parts = rawLoc.filter((part, index) => !(index === 0 && part === 'body'))
      fields.push({ field: parts.join('.'), message: item.msg })
    }
    return fields.length > 0 ? { fields } : null
  }
  if (typeof value !== 'object' || value === null) {
    return null
  }
  const candidate = value as {
    reason?: unknown
    message?: unknown
    paths?: unknown
    fields?: unknown
    missing?: unknown
  }
  const details: ErrorDetails = {}
  if (typeof candidate.reason === 'string') {
    details.reason = candidate.reason
  }
  if (typeof candidate.message === 'string') {
    details.message = candidate.message
  }
  if (Array.isArray(candidate.paths)) {
    details.paths = candidate.paths.filter((path): path is string => typeof path === 'string')
  }
  if (Array.isArray(candidate.fields)) {
    details.fields = candidate.fields.filter(isValidationField)
  }
  if (Array.isArray(candidate.missing)) {
    details.missing = candidate.missing.filter((key): key is string => typeof key === 'string')
  }
  return details.reason || details.message || details.paths || details.fields || details.missing
    ? details
    : null
}

function isValidationField(value: unknown): value is ValidationField {
  if (typeof value !== 'object' || value === null) {
    return false
  }
  const candidate = value as { field?: unknown; message?: unknown }
  return typeof candidate.field === 'string' && typeof candidate.message === 'string'
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (init?.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  let response: Response
  try {
    response = await fetch(path, { ...init, headers })
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') {
      throw cause
    }
    throw new ApiError(0, {
      code: 'network_error',
      message: '无法连接后端服务，请确认服务已启动',
    })
  }

  if (!response.ok) {
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      payload = undefined
    }
    if (isErrorPayload(payload)) {
      throw new ApiError(response.status, payload, errorDetails(payload.details))
    }
    throw new ApiError(response.status, {
      code: 'unexpected_error',
      message: FALLBACK_MESSAGES[response.status] ?? `请求失败（HTTP ${response.status}）`,
    })
  }

  return (await response.json()) as T
}

function worldPath(worldId: string): string {
  return `/api/worlds/${encodeURIComponent(worldId)}`
}

export const queryKeys = {
  worlds: ['worlds'] as const,
  credentials: ['credentials'] as const,
  plugins: ['plugins'] as const,
  prompts: ['prompts'] as const,
  appearance: ['appearance'] as const,
  themes: ['appearance', 'themes'] as const,
  updates: ['updates'] as const,
  promptPreview: (worldId: string | null, focus: string) =>
    ['prompt-preview', worldId ?? 'none', focus] as const,
  world: (worldId: string) => ['world', worldId] as const,
  story: (worldId: string) => ['world', worldId, 'story'] as const,
  run: (worldId: string) => ['world', worldId, 'run'] as const,
  directorEvents: (worldId: string) => ['world', worldId, 'events'] as const,
  playerAction: (worldId: string) => ['world', worldId, 'player-action'] as const,
  tree: (worldId: string) => ['world', worldId, 'tree'] as const,
  changes: (worldId: string) => ['world', worldId, 'changes'] as const,
  externalRoots: (worldId: string) => ['world', worldId, 'roots'] as const,
  history: (worldId: string) => ['world', worldId, 'history'] as const,
  cleanupPreview: (worldId: string) => ['world', worldId, 'cleanup'] as const,
}

/** Every query a world page shows is stale, and so is the world list. */
export function refreshWorld(queryClient: QueryClient, worldId: string): void {
  queryClient.invalidateQueries({ queryKey: queryKeys.world(worldId) })
  queryClient.invalidateQueries({ queryKey: queryKeys.worlds })
}

export const api = {
  listWorlds: (signal?: AbortSignal) => request<components['schemas']['WorldListResponse']>('/api/worlds', { signal }),
  createWorld: (name: string, signal?: AbortSignal) =>
    request<components['schemas']['WorldPayload']>('/api/worlds', {
      method: 'POST',
      body: JSON.stringify({ name }),
      signal,
    }),
  openWorld: (worldId: string, signal?: AbortSignal) =>
    request<components['schemas']['WorldPayload']>(`${worldPath(worldId)}/open`, {
      method: 'POST',
      signal,
    }),
  story: (worldId: string, signal?: AbortSignal) =>
    request<components['schemas']['StoryResponse']>(`${worldPath(worldId)}/story`, { signal }),
  run: (worldId: string, signal?: AbortSignal) =>
    request<RunState>(`${worldPath(worldId)}/run`, { signal }),
  directorEvents: (worldId: string, signal?: AbortSignal) =>
    request<components['schemas']['DirectorEventsResponse']>(
      `${worldPath(worldId)}/director/messages`,
      { signal },
    ),
  sendMessage: (worldId: string, text: string, signal?: AbortSignal) =>
    request<components['schemas']['GenerationResponse']>(
      `${worldPath(worldId)}/director/messages`,
      { method: 'POST', body: JSON.stringify({ text }), signal },
    ),
  generate: (worldId: string, trigger: Trigger, signal?: AbortSignal) =>
    request<components['schemas']['GenerationResponse']>(`${worldPath(worldId)}/generations`, {
      method: 'POST',
      body: JSON.stringify({ trigger }),
      signal,
    }),
  approve: (worldId: string, changeSetId: string, signal?: AbortSignal) =>
    request<components['schemas']['ApproveResponse']>(
      `${worldPath(worldId)}/change-sets/${encodeURIComponent(changeSetId)}/approve`,
      { method: 'POST', signal },
    ),
  reject: (worldId: string, changeSetId: string, signal?: AbortSignal) =>
    request<components['schemas']['RejectResponse']>(
      `${worldPath(worldId)}/change-sets/${encodeURIComponent(changeSetId)}/reject`,
      { method: 'POST', signal },
    ),
  cancel: (worldId: string, signal?: AbortSignal) =>
    request<components['schemas']['CancelResponse']>(
      `${worldPath(worldId)}/interactions/current/cancel`,
      { method: 'POST', signal },
    ),
  setMode: (worldId: string, mode: Mode, signal?: AbortSignal) =>
    request<components['schemas']['ModeResponse']>(`${worldPath(worldId)}/mode`, {
      method: 'POST',
      body: JSON.stringify({ mode }),
      signal,
    }),
  tree: (worldId: string, signal?: AbortSignal) =>
    request<WorldTree>(`${worldPath(worldId)}/tree`, { signal }),
  changes: (worldId: string, signal?: AbortSignal) =>
    request<ManualChangesResponse>(`${worldPath(worldId)}/changes`, { signal }),
  commitChanges: (worldId: string, note: string | null, signal?: AbortSignal) =>
    request<CommitManualChangesResult>(`${worldPath(worldId)}/changes/commit`, {
      method: 'POST',
      body: JSON.stringify({ note }),
      signal,
    }),
  discardChanges: (worldId: string, paths: string[] | null, signal?: AbortSignal) =>
    request<DiscardManualChangesResult>(`${worldPath(worldId)}/changes/discard`, {
      method: 'POST',
      body: JSON.stringify({ paths }),
      signal,
    }),
  readWorldFile: (worldId: string, path: string, signal?: AbortSignal) =>
    request<WorldFileResponse>(
      `${worldPath(worldId)}/files?path=${encodeURIComponent(path)}`,
      { signal },
    ),
  writeWorldFile: (
    worldId: string,
    path: string,
    content: string,
    beforeSha256: string | null,
    signal?: AbortSignal,
  ) =>
    request<components['schemas']['WriteWorldFileResponse']>(`${worldPath(worldId)}/files`, {
      method: 'PUT',
      body: JSON.stringify({ path, content, before_sha256: beforeSha256 }),
      signal,
    }),
  deleteWorldFile: (worldId: string, path: string, signal?: AbortSignal) =>
    request<components['schemas']['DeleteWorldFileResponse']>(`${worldPath(worldId)}/files`, {
      method: 'DELETE',
      body: JSON.stringify({ path }),
      signal,
    }),
  setPlayer: (worldId: string, playerEntity: string | null, signal?: AbortSignal) =>
    request<components['schemas']['PlayerResponse']>(`${worldPath(worldId)}/player`, {
      method: 'POST',
      body: JSON.stringify({ player_entity: playerEntity }),
      signal,
    }),
  getPlayerAction: (worldId: string, signal?: AbortSignal) =>
    request<PlayerActionPayload>(`${worldPath(worldId)}/player-action`, { signal }),
  savePlayerAction: (worldId: string, text: string, signal?: AbortSignal) =>
    request<PlayerActionPayload>(`${worldPath(worldId)}/player-action`, {
      method: 'PUT',
      body: JSON.stringify({ text } satisfies PlayerActionUpdate),
      signal,
    }),
  externalRoots: (worldId: string, signal?: AbortSignal) =>
    request<ExternalRoots>(`${worldPath(worldId)}/external-roots`, { signal }),
  addExternalRoot: (worldId: string, path: string, signal?: AbortSignal) =>
    request<ExternalRoots>(`${worldPath(worldId)}/external-roots`, {
      method: 'POST',
      body: JSON.stringify({ path }),
      signal,
    }),
  removeExternalRoot: (worldId: string, path: string, signal?: AbortSignal) =>
    request<ExternalRoots>(`${worldPath(worldId)}/external-roots`, {
      method: 'DELETE',
      body: JSON.stringify({ path }),
      signal,
    }),
  history: (worldId: string, signal?: AbortSignal) =>
    request<HistoryResponse>(`${worldPath(worldId)}/history`, { signal }),
  rollback: (worldId: string, nodeSha: string, signal?: AbortSignal) =>
    request<HistoryActionResult>(`${worldPath(worldId)}/history/rollback`, {
      method: 'POST',
      body: JSON.stringify({ node_sha: nodeSha }),
      signal,
    }),
  editInput: (worldId: string, nodeSha: string, text: string, signal?: AbortSignal) =>
    request<EditInputResult>(`${worldPath(worldId)}/history/edit-input`, {
      method: 'POST',
      body: JSON.stringify({ node_sha: nodeSha, text }),
      signal,
    }),
  forkLine: (worldId: string, nodeSha: string, name: string, signal?: AbortSignal) =>
    request<BranchResult>(`${worldPath(worldId)}/history/branch`, {
      method: 'POST',
      body: JSON.stringify({ node_sha: nodeSha, name }),
      signal,
    }),
  switchLine: (worldId: string, line: string, signal?: AbortSignal) =>
    request<HistoryActionResult>(`${worldPath(worldId)}/history/switch`, {
      method: 'POST',
      body: JSON.stringify({ line }),
      signal,
    }),
  cleanupPreview: (worldId: string, signal?: AbortSignal) =>
    request<CleanupPreview>(`${worldPath(worldId)}/history/gc`, { signal }),
  cleanupRun: (worldId: string, signal?: AbortSignal) =>
    request<CleanupResult>(`${worldPath(worldId)}/history/gc`, { method: 'POST', signal }),
  credentials: (signal?: AbortSignal) => request<CredentialsPayload>('/api/credentials', { signal }),
  saveCredentials: (payload: CredentialsUpdate, signal?: AbortSignal) =>
    request<CredentialsPayload>('/api/credentials', {
      method: 'PUT',
      body: JSON.stringify(payload),
      signal,
    }),
  testCredentials: (payload: CredentialsTestRequest, signal?: AbortSignal) =>
    request<CredentialsTestResult>('/api/credentials/test', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal,
    }),
  discoverModels: (payload: CredentialsModelsRequest, signal?: AbortSignal) =>
    request<CredentialsModelsResult>('/api/credentials/models', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal,
    }),
  plugins: (signal?: AbortSignal) =>
    request<components['schemas']['PluginsListResponse']>('/api/plugins', { signal }),
  savePlugin: (pluginId: string, payload: PluginUpdate, signal?: AbortSignal) =>
    request<components['schemas']['PluginListItem']>(`/api/plugins/${encodeURIComponent(pluginId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
      signal,
    }),
  runPluginAction: (
    pluginId: string,
    action: string,
    body: { world_id?: string; round?: number; arguments: Record<string, unknown> },
    signal?: AbortSignal,
  ) =>
    request<PluginActionResponse>(
      `/api/plugins/${encodeURIComponent(pluginId)}/actions/${encodeURIComponent(action)}`,
      { method: 'POST', body: JSON.stringify(body), signal },
    ),
  cancelPluginAction: (
    pluginId: string,
    action: string,
    body: components['schemas']['PluginCancelRequest'],
    signal?: AbortSignal,
  ) =>
    request<components['schemas']['PluginCancelResponse']>(
      `/api/plugins/${encodeURIComponent(pluginId)}/actions/${encodeURIComponent(action)}/cancel`,
      { method: 'POST', body: JSON.stringify(body), signal },
    ),
  prompts: (signal?: AbortSignal) => request<PromptPresetPayload>('/api/prompts', { signal }),
  appearance: (signal?: AbortSignal) => request<Appearance>('/api/appearance', { signal }),
  saveAppearance: (payload: AppearanceUpdate, signal?: AbortSignal) =>
    request<Appearance>('/api/appearance', {
      method: 'PUT',
      body: JSON.stringify(payload),
      signal,
    }),
  themes: (signal?: AbortSignal) => request<ThemesResponse>('/api/appearance/themes', { signal }),
  savePrompts: (payload: PromptPresetUpdate, signal?: AbortSignal) =>
    request<PromptPresetPayload>('/api/prompts', {
      method: 'PUT',
      body: JSON.stringify(payload),
      signal,
    }),
  previewPrompts: (payload: PromptPreviewRequest, signal?: AbortSignal) =>
    request<PromptPreviewResult>('/api/prompts/preview', {
      method: 'POST',
      body: JSON.stringify(payload),
      signal,
    }),
  updates: (signal?: AbortSignal) => request<UpdateStatus>('/api/updates', { signal }),
  checkUpdates: (signal?: AbortSignal) =>
    request<UpdateStatus>('/api/updates/check', { method: 'POST', signal }),
  stageUpdate: (signal?: AbortSignal) =>
    request<UpdateStatus>('/api/updates/stage', { method: 'POST', signal }),
  cancelStageUpdate: (signal?: AbortSignal) =>
    request<UpdateStatus>('/api/updates/stage', { method: 'DELETE', signal }),
  applyUpdate: (signal?: AbortSignal) =>
    request<UpdateApplyResult>('/api/updates/apply', { method: 'POST', signal }),
  dismissUpdateResult: (signal?: AbortSignal) =>
    request<UpdateStatus>('/api/updates/result', { method: 'DELETE', signal }),
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return `${error.message}（${error.code}）`
  }
  if (error instanceof Error) {
    return error.message
  }
  return '未知错误'
}

export const HISTORY_REASON_MESSAGES: Record<string, string> = {
  generating: '生成中',
  pending: '有待批准的变更集，请先批准或拒绝',
  interrupted: '有一个交互还没结束，请先取消它',
  workspace_dirty: '工作区有未提交的手动修改，请前往「世界状态」提交或放弃',
  staged: 'Git 暂存区有未提交改动，请先在 Git 中取消暂存或提交',
  forbidden_changes: '包含系统文件或不支持的文件改动，请先还原后再提交',
  branch_exists: '线路名已存在',
  node: '目标节点无效',
  line: '目标线路不存在',
  mode_blocked: '当前模式不支持该操作',
  change_set: '该变更集已不存在',
}

/**
 * A Chinese message for a history endpoint failure: known conflict reasons and
 * invalid-target messages are mapped, everything else falls back to the server
 * message without appending the raw English code.
 */
export function historyErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const reason = error.details?.reason
    if (reason !== undefined && reason in HISTORY_REASON_MESSAGES) {
      return HISTORY_REASON_MESSAGES[reason]
    }
    return error.message
  }
  if (error instanceof Error) {
    return error.message
  }
  return '未知错误'
}
