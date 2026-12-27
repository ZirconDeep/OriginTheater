import { useMemo, useState, type CSSProperties } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Tree, adjustMoveIndex } from 'react-arborist'

import {
  HistoryEditDialog,
  HistoryRow,
  NodeEditDialog,
  NodeRow,
  type PromptGroup,
} from '../components/PromptTreeParts'
import {
  ancestorHasBudget,
  ancestorIds,
  applyMove,
  collectSubtreeIds,
  containsToolRules,
  findNode,
  isGroup,
  isToolRules,
  removeNode,
  type PromptTreeNode,
  type RoundHistoryNode,
} from '../lib/promptTree'
import {
  createPresetDraft,
  isValidBudgetInput,
  newNodeId,
  normalizePreset,
  presetDirty,
  toWirePreset,
  type PresetDraft,
} from '../lib/promptPreset'
import {
  previewMessageBody,
  previewMessageLabel,
  type PreviewMessage,
} from '../lib/previewMessages'
import {
  PREVIEW_OFF,
  historyStatsText,
  previewKey,
  previewRequest,
  type PreviewGroup,
  type PreviewTarget,
} from '../lib/promptPreview'

import {
  api,
  errorMessage,
  queryKeys,
  type PromptPreviewResult,
  type ValidationField,
} from '../api/client'

const VARIABLE_RE = /\{\{\s*([a-zA-Z][\w.]*)(:[^{}]*)?\s*\}\}/g

const DIAGNOSIS_REASONS: Record<string, string> = {
  path_not_found: '路径不存在或不可读',
  forbidden_path: '该路径不允许引用',
  invalid_path: '路径写法无效',
  not_implemented: '该变量尚未实现',
  unknown_variable: '未知变量',
  no_data: '缺少数据（未选择世界时世界相关变量无法解析）',
}

const KNOWN_VARIABLES = new Set([
  'world.name',
  'round.number',
  'round.narrative_path',
  'plot.recent',
  'player',
  'concepts',
  'chat.recent',
])

const FIELD_LABELS: Array<[RegExp, string]> = [
  [/^system$/, '系统提示组'],
  [/^context$/, '世界快照组'],
  [/^history$/, '本轮历史'],
  [/^system\.(\d+)$/, '系统提示组第 $1 个节点'],
  [/^context\.(\d+)$/, '世界快照组第 $1 个节点'],
  [/^system\.(\d+)\.children\.(\d+)$/, '系统提示组第 $1 个分组下的第 $2 个节点'],
  [/^context\.(\d+)\.children\.(\d+)$/, '世界快照组第 $1 个分组下的第 $2 个节点'],
  [/^history\.name$/, '本轮历史名称'],
  [/^history\.budget$/, '本轮历史预算'],
  [/^history\.enabled$/, '本轮历史开关'],
  [/^total_budget$/, '总预算'],
  [/^preset_id$/, '预设标识'],
  [/^schema_version$/, '版本'],
]

function presetFieldLabel(field: string): string {
  for (const [pattern, label] of FIELD_LABELS) {
    if (pattern.test(field)) {
      return field.replace(pattern, label)
    }
  }
  return field
}

function mapEffectiveEnabled(nodes: PromptTreeNode[]): Map<string, boolean> {
  const result = new Map<string, boolean>()
  const walk = (list: PromptTreeNode[], parentEnabled: boolean): void => {
    for (const node of list) {
      const active = parentEnabled && (isToolRules(node) || node.enabled)
      result.set(node.id, active)
      walk(node.children, active)
    }
  }
  walk(nodes, true)
  return result
}

function mapNodes(
  nodes: PromptTreeNode[],
  id: string,
  fn: (node: PromptTreeNode) => PromptTreeNode,
): PromptTreeNode[] {
  return nodes.map((node) => {
    if (node.id === id) {
      return fn(node)
    }
    if (node.children.length) {
      return { ...node, children: mapNodes(node.children, id, fn) }
    }
    return node
  })
}

export function PromptTreePage() {
  const queryClient = useQueryClient()
  const presetQuery = useQuery({
    queryKey: queryKeys.prompts,
    queryFn: (context) => api.prompts(context.signal),
  })
  const worldsQuery = useQuery({
    queryKey: queryKeys.worlds,
    queryFn: (context) => api.listWorlds(context.signal),
  })

  const [draft, setDraft] = useState<PresetDraft | null>(null)
  const [nodeBudgetDrafts, setNodeBudgetDrafts] = useState<Record<string, string>>({})
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [isEditingRoundHistory, setIsEditingRoundHistory] = useState(false)
  const [previewWorld, setPreviewWorld] = useState('')
  // Previews open only via buttons: one node, one group, or the whole
  // request (which is the only target that appends the current input tail).
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget>(PREVIEW_OFF)
  const [saveError, setSaveError] = useState<string | null>(null)

  const payload = presetQuery.data
  const canonical = useMemo(() => normalizePreset(payload?.preset), [payload])
  const toolRulesText = payload?.tool_rules_text ?? ''
  const storedSystem = canonical.system
  const storedContext = canonical.context
  const storedHistory = canonical.history
  const storedTotal = canonical.totalBudget
  const loading = presetQuery.isPending
  const loadError = presetQuery.isError ? errorMessage(presetQuery.error) : null

  function ensureDraft(): PresetDraft {
    if (draft) {
      return draft
    }
    const next = createPresetDraft(canonical)
    setDraft(next)
    return next
  }

  const saveMutation = useMutation({
    mutationFn: (body: ReturnType<typeof toWirePreset>) => api.savePrompts(body),
    onSuccess: (savedPayload) => {
      queryClient.setQueryData(queryKeys.prompts, savedPayload)
      setSaveError(null)
      setDraft(null)
      setNodeBudgetDrafts({})
      queryClient.invalidateQueries({ queryKey: ['prompt-preview'] })
    },
    onError: (error) => {
      const fields = (error as { details?: { fields?: ValidationField[] } }).details?.fields
      setSaveError(
        fields?.length
          ? fields.map((f) => `${presetFieldLabel(f.field)}：${f.message}`).join('；')
          : errorMessage(error),
      )
    },
  })

  const isDirty = draft !== null && presetDirty(draft, canonical)
  const hasAnyBudgetDraft = Object.keys(nodeBudgetDrafts).length > 0
  const presetValid = presetQuery.isSuccess && payload?.valid === true
  const storedNodeIds = useMemo(() => {
    const ids = new Set<string>()
    const walk = (nodes: ReadonlyArray<{ id?: string; children?: ReadonlyArray<unknown> | null }> | undefined): void => {
      for (const node of nodes ?? []) {
        if (node.id) {
          ids.add(node.id)
        }
        walk(node.children as ReadonlyArray<{ id?: string; children?: ReadonlyArray<unknown> | null }> | undefined)
      }
    }
    if (payload?.preset && payload.valid) {
      walk(payload.preset.system)
      walk(payload.preset.context)
      if (payload.preset.history?.id) {
        ids.add(payload.preset.history.id)
      }
    }
    return ids
  }, [payload])

  function save(): void {
    if (!draft || !presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    // A damaged file (preset === null) is repaired by saving the draft.
    saveMutation.mutate(toWirePreset(draft, payload?.preset?.preset_id))
  }

  // Background full stats drive per-node character badges automatically; the
  // explicit preview drawer below stays user-triggered.
  const statsQuery = useQuery({
    queryKey: queryKeys.promptPreview(previewWorld || null, '#full'),
    queryFn: (context) =>
      api.previewPrompts(previewRequest({ kind: 'full' }, previewWorld || null), context.signal),
    enabled: presetValid,
  })
  const statsData = statsQuery.data
  const statsById = useMemo(
    () => new Map((statsData?.node_stats ?? []).map((item) => [item.node_id, item])),
    [statsData],
  )

  // The inline preview follows the stored preset (node ids live there); while
  // a draft exists its ids match because drafts clone the stored tree.
  const previewQuery = useQuery({
    queryKey: queryKeys.promptPreview(previewWorld || null, previewKey(previewTarget)),
    queryFn: (context) =>
      api.previewPrompts(previewRequest(previewTarget, previewWorld || null), context.signal),
    enabled: previewTarget.kind !== 'off' && presetValid,
  })
  const previewOpen = previewTarget.kind !== 'off'
  const preview: PromptPreviewResult | undefined = previewQuery.data

  const systemTree = draft ? draft.system : storedSystem
  const contextTree = draft ? draft.context : storedContext
  const historyNode = draft ? draft.history : storedHistory
  const systemEnabledMap = useMemo(() => mapEffectiveEnabled(systemTree), [systemTree])
  const contextEnabledMap = useMemo(() => mapEffectiveEnabled(contextTree), [contextTree])
  const editingNode = editingId
    ? findNode(systemTree, editingId) ?? findNode(contextTree, editingId)
    : null
  const selectedNode = selectedId
    ? findNode(systemTree, selectedId) ?? findNode(contextTree, selectedId)
    : null
  const canDeleteSelected = selectedNode !== null && !containsToolRules(selectedNode)

  const invalidVariables = useMemo(() => {
    if (!editingNode || isToolRules(editingNode) || editingNode.text === null) {
      return []
    }
    const found: string[] = []
    for (const match of editingNode.text.matchAll(VARIABLE_RE)) {
      const name = match[1] + (match[2] ?? '')
      const known = KNOWN_VARIABLES.has(name) || name.startsWith('path:')
      if (!known && !found.includes(match[0])) {
        found.push(match[0])
      }
    }
    return found
  }, [editingNode])

  const totalBudgetValid = useMemo(
    () => isValidBudgetInput(draft?.totalBudget ?? storedTotal),
    [draft, storedTotal],
  )
  const historyBudgetText = draft?.historyBudget ?? canonical.historyBudget
  const historyBudgetValid = useMemo(
    () => isValidBudgetInput(historyBudgetText),
    [historyBudgetText],
  )
  const invalidNodeBudgetNames = useMemo(() => {
    const names: string[] = []
    for (const [id, raw] of Object.entries(nodeBudgetDrafts)) {
      if (isValidBudgetInput(raw)) {
        continue
      }
      const node = findNode(systemTree, id) ?? findNode(contextTree, id)
      if (node) {
        names.push(node.name)
      }
    }
    return names
  }, [nodeBudgetDrafts, systemTree, contextTree])
  const editingBudgetText = editingNode
    ? (nodeBudgetDrafts[editingNode.id] ?? (editingNode.budget === null ? '' : String(editingNode.budget)))
    : ''
  const editingBudgetValid = editingNode ? isValidBudgetInput(editingBudgetText) : true

  const canSave =
    isDirty &&
    !saveMutation.isPending &&
    totalBudgetValid &&
    historyBudgetValid &&
    invalidNodeBudgetNames.length === 0 &&
    presetQuery.isSuccess

  function updateNode(id: string, patch: Partial<PromptTreeNode>): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    setDraft({
      ...current,
      system: mapNodes(current.system, id, (node) => ({ ...node, ...patch })),
      context: mapNodes(current.context, id, (node) => ({ ...node, ...patch })),
    })
  }

  function updateNodeBudget(id: string, raw: string): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    setNodeBudgetDrafts((prev) => ({ ...prev, [id]: raw }))
    const trimmed = raw.trim()
    if (trimmed === '') {
      updateNode(id, { budget: null })
    } else if (isValidBudgetInput(trimmed)) {
      updateNode(id, { budget: Number(trimmed) })
    }
  }

  function updateHistory(patch: Partial<RoundHistoryNode>): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    setDraft({ ...current, history: { ...current.history, ...patch } })
  }

  function updateHistoryBudget(raw: string): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    const trimmed = raw.trim()
    const nextBudget =
      trimmed === '' ? null : isValidBudgetInput(trimmed) ? Number(trimmed) : current.history.budget
    setDraft({
      ...current,
      historyBudget: raw,
      history: { ...current.history, budget: nextBudget },
    })
  }

  function updateEditing(patch: Partial<PromptTreeNode>): void {
    if (editingId) {
      updateNode(editingId, patch)
    }
  }

  function addNode(section: PromptGroup, kind: 'group' | 'leaf'): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    const node: PromptTreeNode =
      kind === 'group'
        ? { id: newNodeId(), name: '新分组', enabled: true, text: null, children: [], budget: null }
        : { id: newNodeId(), name: '新节点', enabled: true, text: '', children: [], budget: null }
    setDraft({ ...current, [section]: [...current[section], node] })
    setSelectedId(node.id)
    setIsEditingRoundHistory(false)
    setEditingId(node.id)
  }

  function removeSelected(): void {
    const targetId = selectedId
    if (!targetId) {
      return
    }
    const draftNow = ensureDraft()
    const target =
      findNode(draftNow.system, targetId) ?? findNode(draftNow.context, targetId)
    if (!target || containsToolRules(target)) {
      return
    }
    if (target.children.length > 0) {
      const ok = window.confirm(`删除分组「${target.name}」会连同其中 ${target.children.length} 个子节点一起删除，确定吗？`)
      if (!ok) {
        return
      }
    }
    const deletedIds = new Set(collectSubtreeIds(target))
    setDraft({
      ...draftNow,
      system: removeNode(draftNow.system, targetId),
      context: removeNode(draftNow.context, targetId),
    })
    setNodeBudgetDrafts((prev) => {
      const next = { ...prev }
      for (const id of deletedIds) {
        delete next[id]
      }
      return next
    })
    setSelectedId(null)
    setEditingId((current) => (current !== null && deletedIds.has(current) ? null : current))
    setPreviewTarget((current) =>
      current.kind === 'node' && deletedIds.has(current.id) ? PREVIEW_OFF : current,
    )
  }

  /** A drag move lands in the draft: same parent reorders, new parent re-parents. */
  function onDragMove(
    section: PromptGroup,
    dragIds: string[],
    parentId: string | null,
    index: number,
  ): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    const nextTree = applyMove(adjustMoveIndex, current[section], dragIds, parentId, index)
    if (nextTree === current[section]) {
      return
    }
    const movingToolRules = dragIds.some((id) => {
      const node = findNode(current[section], id)
      return node !== null && containsToolRules(node)
    })
    if (movingToolRules && parentId !== null) {
      const ancestors = ancestorIds(nextTree, parentId)
      if (ancestors.length > 0) {
        setNodeBudgetDrafts((prev) => {
          const next = { ...prev }
          for (const id of ancestors) {
            delete next[id]
          }
          return next
        })
      }
    }
    setDraft({
      ...current,
      [section]: nextTree,
    })
  }

  const worldOptions = worldsQuery.data?.worlds ?? []

  function onPreview(id: string): void {
    setPreviewTarget((current) =>
      current.kind === 'node' && current.id === id ? PREVIEW_OFF : { kind: 'node', id },
    )
  }

  function onPreviewGroup(group: PreviewGroup): void {
    setPreviewTarget((current) =>
      current.kind === 'group' && current.group === group
        ? PREVIEW_OFF
        : { kind: 'group', group },
    )
  }

  function onPreviewFull(): void {
    setPreviewTarget((current) => (current.kind === 'full' ? PREVIEW_OFF : { kind: 'full' }))
  }

  return (
    <section className="prompt-tree-page">
      <header className="prompt-tree-header">
        <h1>提示词</h1>
        <p className="prompt-tree-subtitle">
          全局预设，所有世界与模式共用；改动在下次生成时生效，不产生历史节点。
        </p>
        {payload && !payload.valid && payload.error ? (
          <p className="prompt-tree-error" role="alert">
            {payload.error}（下方显示内置默认内容，编辑后保存即可修复）
          </p>
        ) : null}
      </header>

      <div className="prompt-preview-controls">
        <label>
          预览世界
          <select value={previewWorld} onChange={(e) => setPreviewWorld(e.target.value)}>
            <option value="">（未选择）</option>
            {worldOptions.map((world) => (
              <option key={world.id ?? world.name} value={world.id ?? ''}>
                {world.name}
              </option>
            ))}
          </select>
        </label>
        {isDirty && statsData ? (
          <span className="prompt-stale-badge">计数为已保存版本</span>
        ) : null}
        {statsQuery.isError ? (
          <span className="prompt-tree-error">
            统计加载失败：{errorMessage(statsQuery.error)}
          </span>
        ) : null}
        <button
          type="button"
          className="prompt-preview-full"
          onClick={onPreviewFull}
          aria-pressed={previewTarget.kind === 'full'}
          disabled={!presetValid}
          title={
            presetValid
              ? '按已保存的预设展开完整请求：系统提示、世界快照、本轮历史与当前输入占位'
              : '预设损坏，请先保存修复后再预览'
          }
        >
          预览完整请求
        </button>
        {previewOpen ? (
          <button
            type="button"
            className="prompt-preview-close"
            onClick={() => setPreviewTarget(PREVIEW_OFF)}
          >
            关闭预览
          </button>
        ) : null}
      </div>

      {loadError ? <p className="prompt-tree-error">{loadError}</p> : null}

      <div className="prompt-tree-body">
        {(['system', 'context'] as const).map((section) => {
          const tree = section === 'system' ? systemTree : contextTree
          const enabledMap = section === 'system' ? systemEnabledMap : contextEnabledMap
          const contextTruncated = section === 'context' && Boolean(statsData?.context_warning)
          const sectionSummary = !statsData
            ? ''
            : section === 'system'
              ? `共 ${statsData.system_chars} 字符`
              : `共 ${statsData.context_chars} 字符${contextTruncated ? ' · 已截断' : ''}`
          const sectionHasSelected =
            selectedId !== null && findNode(tree, selectedId) !== null
          return (
            <section key={section} className="prompt-tree-group">
              <header className="prompt-group-head">
                <h2>{section === 'system' ? '系统提示' : '世界快照'}</h2>
                <span className="prompt-group-hint">
                  {section === 'system' ? '静态规则，默认不限' : '选配的概念/引用与最近正文'}
                </span>
                {section === 'context' ? (
                  <label className="prompt-context-budget">
                    上限
                    <input
                      value={draft?.totalBudget ?? storedTotal}
                      disabled={loading || loadError !== null || saveMutation.isPending}
                      onChange={(event) => {
                        if (!presetQuery.isSuccess || saveMutation.isPending) {
                          return
                        }
                        const base = ensureDraft()
                        setDraft({ ...base, totalBudget: event.target.value })
                      }}
                      placeholder="留空不限"
                    />
                  </label>
                ) : null}
                {sectionSummary ? (
                  <span
                    className={`prompt-group-stat${contextTruncated ? ' truncated' : ''}`}
                    title="字符数（非 token）"
                  >
                    {sectionSummary}
                  </span>
                ) : null}
                <button
                  type="button"
                  title={presetValid ? '预览整组展开结果' : '预设损坏，请先保存修复后再预览'}
                  onClick={() => onPreviewGroup(section)}
                  disabled={!tree.length || !presetValid}
                >
                  {previewTarget.kind === 'group' && previewTarget.group === section
                    ? '收起预览'
                    : '预览全部'}
                </button>
                <button
                  type="button"
                  onClick={() => addNode(section, 'leaf')}
                  disabled={!presetQuery.isSuccess || saveMutation.isPending}
                >
                  加节点
                </button>
                <button
                  type="button"
                  onClick={() => addNode(section, 'group')}
                  disabled={!presetQuery.isSuccess || saveMutation.isPending}
                >
                  加分组
                </button>
                <button
                  type="button"
                  onClick={removeSelected}
                  disabled={
                    !sectionHasSelected ||
                    !canDeleteSelected ||
                    !presetQuery.isSuccess ||
                    saveMutation.isPending
                  }
                  title={
                    sectionHasSelected && !canDeleteSelected
                      ? '工具规则节点及包含它的分组不能删除'
                      : undefined
                  }
                >
                  删除所选
                </button>
              </header>
              {loading ? <p className="prompt-node-empty">预设加载中…</p> : null}
              <div className="prompt-arborist">
                <Tree<PromptTreeNode>
                  data={tree}
                  childrenAccessor={(node) => (isGroup(node) ? node.children : null)}
                  width="100%"
                  height={Math.min(480, Math.max(140, treeHeight(tree)))}
                  indent={18}
                  rowHeight={34}
                  openByDefault
                  disableMultiSelection
                  disableDrop={({ parentNode, dragNodes }) => {
                    if (dragNodes.length === 0) {
                      return true
                    }
                    const parentId = parentNode.level >= 0 ? parentNode.data.id : null
                    if (parentNode.level >= 0 && !isGroup(parentNode.data)) {
                      return true
                    }
                    if (
                      dragNodes.some((dragNode) => containsToolRules(dragNode.data)) &&
                      ancestorHasBudget(tree, parentId)
                    ) {
                      return true
                    }
                    return false
                  }}
                  onMove={(move) => {
                    onDragMove(section, move.dragIds, move.parentId, move.index)
                  }}
                  onSelect={(nodes) => {
                    const id = nodes[0]?.id ?? null
                    setSelectedId(id)
                  }}
                  onActivate={(activated) => {
                    setSelectedId(activated.id)
                    setIsEditingRoundHistory(false)
                    setEditingId(activated.id)
                  }}
                >
                  {(rowProps) => {
                    const raw: PromptTreeNode = rowProps.node.data
                    const style: CSSProperties = rowProps.style
                    const dragHandle = rowProps.dragHandle
                    return (
                      <NodeRow
                        node={raw}
                        nodeApi={rowProps.node}
                        style={style}
                        dragHandle={dragHandle}
                        section={section}
                        selectedId={selectedId}
                        effectiveEnabled={enabledMap.get(raw.id) ?? raw.enabled}
                        stat={statsById.get(raw.id)}
                        toolRulesChars={isToolRules(raw) ? toolRulesText.length : undefined}
                        previewing={previewTarget.kind === 'node' && previewTarget.id === raw.id}
                        previewDisabled={!presetValid || !storedNodeIds.has(raw.id)}
                        previewDisabledTitle={
                          !presetValid
                            ? '预设损坏，请先保存修复后再预览'
                            : !storedNodeIds.has(raw.id)
                              ? '保存后可预览此节点'
                              : undefined
                        }
                        disabled={!presetQuery.isSuccess || saveMutation.isPending}
                        onOpen={(id) => {
                          setSelectedId(id)
                          setIsEditingRoundHistory(false)
                          setEditingId(id)
                        }}
                        onQuickPreview={(id) => {
                          onPreview(id)
                        }}
                        onToggleNode={(sectionId, id, enabled) => {
                          if (!presetQuery.isSuccess || saveMutation.isPending) {
                            return
                          }
                          const current = ensureDraft()
                          setDraft({
                            ...current,
                            [sectionId]: mapNodes(current[sectionId], id, (n) =>
                              isToolRules(n) ? n : { ...n, enabled },
                            ),
                          })
                        }}
                      />
                    )
                  }}
                </Tree>
              </div>
            </section>
          )
        })}

        <section className="prompt-tree-group prompt-history-group">
          <header className="prompt-group-head">
            <h2>本轮历史</h2>
            <span className="prompt-group-hint">引擎节点，默认不限</span>
            {statsData ? (
              <span className="prompt-group-stat" title="紧凑 JSON 字符数（非 token）">
                {statsData.history_available
                  ? statsData.history_enabled
                    ? `${statsData.history_included}/${statsData.history_completed} 条交互`
                    : '已禁用'
                  : '未选世界'}
              </span>
            ) : null}
            <button
              type="button"
              title={presetValid ? '预览本轮历史展开结果' : '预设损坏，请先保存修复后再预览'}
              onClick={() => onPreviewGroup('history')}
              disabled={!presetValid}
            >
              {previewTarget.kind === 'group' && previewTarget.group === 'history'
                ? '收起预览'
                : '预览全部'}
            </button>
          </header>
          {loading ? <p className="prompt-node-empty">预设加载中…</p> : null}
          <div className="prompt-history-list">
            <HistoryRow
              node={historyNode}
              historyStats={statsData}
              selected={isEditingRoundHistory}
              disabled={!presetQuery.isSuccess || saveMutation.isPending}
              onOpen={() => {
                setEditingId(null)
                setSelectedId(null)
                setIsEditingRoundHistory(true)
              }}
              onToggle={(enabled) => updateHistory({ enabled })}
            />
          </div>
        </section>
      </div>

      {editingNode ? (
        <NodeEditDialog
          node={editingNode}
          effectiveEnabled={
            systemEnabledMap.get(editingNode.id) ??
            contextEnabledMap.get(editingNode.id) ??
            editingNode.enabled
          }
          budgetText={editingBudgetText}
          budgetValid={editingBudgetValid}
          stat={statsById.get(editingNode.id)}
          toolRulesText={toolRulesText}
          previewWorld={previewWorld || null}
          previewActive={previewTarget.kind === 'node' && previewTarget.id === editingNode.id}
          previewDisabled={!presetValid || !storedNodeIds.has(editingNode.id)}
          previewDisabledTitle={
            !presetValid
              ? '预设损坏，请先保存修复后再预览'
              : !storedNodeIds.has(editingNode.id)
                ? '保存后可预览此节点'
                : undefined
          }
          previewError={
            previewTarget.kind === 'node' &&
            previewTarget.id === editingNode.id &&
            previewQuery.isError
              ? errorMessage(previewQuery.error)
              : null
          }
          groupPreviewRunning={
            previewTarget.kind === 'group' || previewTarget.kind === 'full'
          }
          previewText={previewTextFor(preview, editingNode.id)}
          previewLoading={previewOpen && previewQuery.isLoading}
          invalidVariables={invalidVariables}
          previewOutdated={isDirty}
          disabled={!presetQuery.isSuccess || saveMutation.isPending}
          onChange={updateEditing}
          onBudgetChange={(raw) => updateNodeBudget(editingNode.id, raw)}
          onPreviewToggle={() => onPreview(editingNode.id)}
          onClose={() => setEditingId(null)}
        />
      ) : null}

      {isEditingRoundHistory ? (
        <HistoryEditDialog
          node={historyNode}
          budgetText={historyBudgetText}
          budgetValid={historyBudgetValid}
          historyChars={statsData?.history_available ? statsData.history_chars : undefined}
          disabled={!presetQuery.isSuccess || saveMutation.isPending}
          onChange={updateHistory}
          onBudgetChange={updateHistoryBudget}
          onClose={() => setIsEditingRoundHistory(false)}
        />
      ) : null}

      {previewOpen ? (
        <div className="prompt-preview">
          {previewQuery.isError ? (
            <p className="prompt-tree-error">{errorMessage(previewQuery.error)}</p>
          ) : null}
          {preview ? (
            <>
              <p className="prompt-preview-note">
                {previewTarget.kind === 'full'
                  ? '完整请求预览（已保存的预设，未保存的改动不包含在内）：系统提示、世界快照、本轮历史与当前输入占位。'
                  : '预览显示已保存的预设中当前所选节点或分组的展开结果（未保存的改动不包含在内）；完整请求与当前输入占位请使用「预览完整请求」。'}
                {previewWorld ? '' : ' 未选择世界时，世界相关变量与本轮历史无法预览。'}
              </p>
              <p className="prompt-preview-stats">
                {previewStatsText(preview, previewTarget, systemTree, contextTree)}
              </p>
              {preview.diagnostics.length > 0 ? (
                <ul className="prompt-preview-diagnostics">
                  {preview.diagnostics.map((item, index) => (
                    <li key={`${item.node_id}-${index}`}>
                      {item.variable} — {DIAGNOSIS_REASONS[item.reason] ?? item.reason}
                    </li>
                  ))}
                </ul>
              ) : null}
              {preview.messages.map((message, index) => (
                <details key={index} open={index === 0}>
                  <summary>{previewMessageLabel(message as PreviewMessage, index)}</summary>
                  <pre>{previewMessageBody(message as PreviewMessage)}</pre>
                </details>
              ))}
              {preview.messages.length === 0 ? (
                <p className="prompt-preview-note">（该预览没有产生消息）</p>
              ) : null}
            </>
          ) : previewQuery.isLoading ? (
            <p>展开中…</p>
          ) : null}
        </div>
      ) : null}

      <footer className="prompt-tree-footer">
        {saveError ? <span className="prompt-tree-error">{saveError}</span> : null}
        {saveMutation.isSuccess && !saveError && !isDirty ? (
          <span className="prompt-saved">已保存</span>
        ) : null}
        {!totalBudgetValid ? (
          <span className="prompt-tree-error">世界快照上限必须是正整数或留空</span>
        ) : null}
        {!historyBudgetValid ? (
          <span className="prompt-tree-error">历史上限必须是正整数或留空</span>
        ) : null}
        {invalidNodeBudgetNames.length > 0 ? (
          <span className="prompt-tree-error">
            节点上限必须是正整数或留空（{invalidNodeBudgetNames.join('、')}）
          </span>
        ) : null}
        <span className="prompt-tree-subtitle">计数单位为字符（非 token）</span>
        <button type="button" onClick={save} disabled={!canSave}>
          {saveMutation.isPending ? '保存中…' : '保存'}
        </button>
        <button
          type="button"
          onClick={() => {
            setDraft(null)
            setNodeBudgetDrafts({})
            setSaveError(null)
          }}
          disabled={!isDirty && !hasAnyBudgetDraft}
        >
          放弃改动
        </button>
      </footer>
    </section>
  )
}

/** A rough pixel height for the virtualized list: rows + group headers. */
function treeHeight(nodes: PromptTreeNode[]): number {
  function count(list: PromptTreeNode[]): number {
    return list.reduce((sum, node) => sum + 1 + (isGroup(node) ? count(node.children) : 0), 0)
  }
  return count(nodes) * 34 + 8
}

function previewStatsText(
  preview: PromptPreviewResult,
  target: PreviewTarget,
  systemTree: PromptTreeNode[],
  contextTree: PromptTreeNode[],
): string {
  const parts: string[] = []
  const showSystem =
    target.kind === 'full' ||
    (target.kind === 'group' && target.group === 'system') ||
    (target.kind === 'node' && findNode(systemTree, target.id) !== null)
  const showContext =
    target.kind === 'full' ||
    (target.kind === 'group' && target.group === 'context') ||
    (target.kind === 'node' && findNode(contextTree, target.id) !== null)
  const showHistory =
    target.kind === 'full' ||
    (target.kind === 'group' && target.group === 'history') ||
    (target.kind === 'node' && !showSystem && !showContext)
  if (showSystem) {
    parts.push(
      `系统消息 ${preview.system_chars} 字符${preview.system_warning ? '（超出常见上限，请检查）' : ''}`,
    )
  }
  if (showContext) {
    parts.push(
      `世界快照 ${preview.context_chars} 字符${preview.context_warning ? '（已按总预算截断，请检查预算配置）' : ''}`,
    )
  }
  if (showHistory) {
    parts.push(historyStatsText(preview))
  }
  return parts.join(' · ')
}

function previewTextFor(
  preview: PromptPreviewResult | undefined,
  nodeId: string,
): string | null {
  if (!preview) {
    return null
  }
  const stat = preview.node_stats.find((item) => item.node_id === nodeId)
  if (!stat) {
    return null // no stat: the node did not render in this preview
  }
  return stat.text
}
