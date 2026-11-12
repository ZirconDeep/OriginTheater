import { useMemo, useState, type CSSProperties } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Tree, adjustMoveIndex } from 'react-arborist'

import { NodeEditDialog, NodeRow } from '../components/PromptTreeParts'
import { applyMove, findNode, removeNode, type PromptTreeNode } from '../lib/promptTree'
import {
  createPresetDraft,
  newNodeId,
  normalizePreset,
  presetDirty,
  toWirePresetNodes,
  type PresetDraft,
} from '../lib/promptPreset'

import {
  api,
  errorMessage,
  queryKeys,
  type PromptPresetUpdate,
  type PromptPreviewResult,
  type ValidationField,
} from '../api/client'

type Entry = 'advance' | 'chat'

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
  [/^user$/, '数据注入组'],
  [/^system\.(\d+)$/, '系统提示组第 $1 个节点'],
  [/^user\.(\d+)$/, '数据注入组第 $1 个节点'],
  [/^system\.(\d+)\.children\.(\d+)$/, '系统提示组第 $1 个分组下的第 $2 个节点'],
  [/^user\.(\d+)\.children\.(\d+)$/, '数据注入组第 $1 个分组下的第 $2 个节点'],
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
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [previewWorld, setPreviewWorld] = useState('')
  const [previewEntry, setPreviewEntry] = useState<Entry>('advance')
  // Which subtree the inline preview shows: '__off__' = closed, null = a
  // whole group, otherwise a node id. Previews open only via buttons.
  const [previewNode, setPreviewNode] = useState<string | null>('__off__')
  const [previewGroup, setPreviewGroup] = useState<'system' | 'user'>('system')
  const [saveError, setSaveError] = useState<string | null>(null)

  const payload = presetQuery.data
  const canonical = useMemo(() => normalizePreset(payload?.preset), [payload])
  const storedSystem = canonical.system
  const storedUser = canonical.user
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
    mutationFn: (body: PromptPresetUpdate) => api.savePrompts(body),
    onSuccess: (savedPayload) => {
      queryClient.setQueryData(queryKeys.prompts, savedPayload)
      setSaveError(null)
      setDraft(null)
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

  function save(): void {
    if (!draft || !presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const totalBudget = draft.totalBudget.trim()
    // A damaged file (preset === null) is repaired by saving the draft.
    saveMutation.mutate({
      schema_version: 1,
      ...(payload?.preset?.preset_id ? { preset_id: payload.preset.preset_id } : {}),
      total_budget: totalBudget === '' ? null : Number(totalBudget),
      system: toWirePresetNodes(draft.system),
      user: toWirePresetNodes(draft.user),
    })
  }

  // The inline preview follows the stored preset (node ids live there); while
  // a draft exists its ids match because drafts clone the stored tree.
  const previewQuery = useQuery({
    queryKey: queryKeys.promptPreview(
      previewWorld || null,
      previewEntry,
      previewNode === null ? `#group:${previewGroup}` : previewNode ? `#${previewNode}` : '',
    ),
    queryFn: (context) =>
      api.previewPrompts(
        {
          world_id: previewWorld || null,
          entry: previewEntry,
          include_node: previewNode && previewNode !== '__off__' ? previewNode : null,
          include_group: previewNode === null ? previewGroup : null,
        },
        context.signal,
      ),
    enabled: previewNode !== '__off__',
  })
  const previewOpen = previewNode !== '__off__'
  const preview: PromptPreviewResult | undefined = previewQuery.data

  const systemTree = draft ? draft.system : storedSystem
  const userTree = draft ? draft.user : storedUser
  const editingNode = editingId
    ? findNode(systemTree, editingId) ?? findNode(userTree, editingId)
    : null

  const invalidVariables = useMemo(() => {
    if (!editingNode || editingNode.text === null) {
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

  const totalBudgetValid = useMemo(() => {
    const raw = (draft?.totalBudget ?? storedTotal).trim()
    if (raw === '') {
      return true
    }
    const value = Number(raw)
    return Number.isInteger(value) && value > 0
  }, [draft, storedTotal])

  const canSave =
    isDirty &&
    !saveMutation.isPending &&
    totalBudgetValid &&
    presetQuery.isSuccess

  function updateNode(id: string, patch: Partial<PromptTreeNode>): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    setDraft({
      ...current,
      system: mapNodes(current.system, id, (node) => ({ ...node, ...patch })),
      user: mapNodes(current.user, id, (node) => ({ ...node, ...patch })),
    })
  }

  function updateEditing(patch: Partial<PromptTreeNode>): void {
    if (editingId) {
      updateNode(editingId, patch)
    }
  }

  function addNode(section: 'system' | 'user', kind: 'group' | 'leaf'): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    const node: PromptTreeNode =
      kind === 'group'
        ? { id: newNodeId(), name: '新分组', enabled: true, entries: 'both', text: null, children: [], budget: null }
        : { id: newNodeId(), name: '新节点', enabled: true, entries: 'both', text: '', children: [], budget: null }
    setDraft({ ...current, [section]: [...current[section], node] })
    setSelectedId(node.id)
    setEditingId(node.id)
  }

  function removeSelected(): void {
    const targetId = selectedId
    if (!targetId) {
      return
    }
    const draftNow = ensureDraft()
    const target =
      findNode(draftNow.system, targetId) ?? findNode(draftNow.user, targetId)
    if (target && target.children.length > 0) {
      const ok = window.confirm(`删除分组「${target.name}」会连同其中 ${target.children.length} 个子节点一起删除，确定吗？`)
      if (!ok) {
        return
      }
    }
    setDraft({
      ...draftNow,
      system: removeNode(draftNow.system, targetId),
      user: removeNode(draftNow.user, targetId),
    })
    setSelectedId(null)
    setEditingId((current) => (current === targetId ? null : current))
  }

  /** A drag move lands in the draft: same parent reorders, new parent re-parents. */
  function onDragMove(
    group: 'system' | 'user',
    dragIds: string[],
    parentId: string | null,
    index: number,
  ): void {
    if (!presetQuery.isSuccess || saveMutation.isPending) {
      return
    }
    const current = ensureDraft()
    setDraft({
      ...current,
      [group]: applyMove(adjustMoveIndex, current[group], dragIds, parentId, index),
    })
  }

  const worldOptions = worldsQuery.data?.worlds ?? []

  function onPreview(id: string | null): void {
    setPreviewNode((current) => {
      if (id === null) {
        return current === null ? '__off__' : null
      }
      return current === id ? '__off__' : id
    })
  }

  function onPreviewGroup(group: 'system' | 'user'): void {
    setPreviewNode((current) => {
      if (current === null && previewGroup === group) {
        return '__off__'
      }
      setPreviewGroup(group)
      return null
    })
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
        <label>
          预览入口
          <select value={previewEntry} onChange={(e) => setPreviewEntry(e.target.value as Entry)}>
            <option value="advance">剧情推进</option>
            <option value="chat">导演对话</option>
          </select>
        </label>
        {previewOpen ? (
          <button
            type="button"
            className="prompt-preview-close"
            onClick={() => setPreviewNode('__off__')}
          >
            关闭预览
          </button>
        ) : null}
      </div>

      {loadError ? <p className="prompt-tree-error">{loadError}</p> : null}

      <div className="prompt-tree-body">
        {(['system', 'user'] as const).map((section) => {
          const tree = section === 'system' ? systemTree : userTree
          return (
            <section key={section} className="prompt-tree-group">
              <header className="prompt-group-head">
                <h2>{section === 'system' ? '系统提示' : '数据注入'}</h2>
                <button
                  type="button"
                  title="预览整组展开结果"
                  onClick={() => onPreviewGroup(section)}
                  disabled={!tree.length}
                >
                  {previewOpen && previewNode === null && previewGroup === section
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
                  disabled={!selectedId || !presetQuery.isSuccess || saveMutation.isPending}
                >
                  删除所选
                </button>
              </header>
              {loading ? <p className="prompt-node-empty">预设加载中…</p> : null}
              <div className="prompt-arborist">
                <Tree<PromptTreeNode>
                  data={tree}
                  childrenAccessor={(node) => (node.text === null ? node.children : null)}
                  width="100%"
                  height={Math.min(480, Math.max(140, treeHeight(tree)))}
                  indent={18}
                  rowHeight={34}
                  openByDefault
                  disableMultiSelection
                  disableDrop={({ parentNode, dragNodes }) =>
                    dragNodes.length === 0 || (parentNode.level >= 0 && parentNode.data.text !== null)
                  }
                  onMove={(move) => {
                    onDragMove(section, move.dragIds, move.parentId, move.index)
                  }}
                  onSelect={(nodes) => {
                    const id = nodes[0]?.id ?? null
                    setSelectedId(id)
                  }}
                  onActivate={(activated) => {
                    setSelectedId(activated.id)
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
                        previewing={previewOpen && previewNode === raw.id}
                        disabled={!presetQuery.isSuccess || saveMutation.isPending}
                        onOpen={(id) => {
                          setSelectedId(id)
                          setEditingId(id)
                        }}
                        onQuickPreview={(id) => {
                          setPreviewNode((current) => (current === id ? '__off__' : id))
                        }}
                        onToggleNode={(sectionId, id, enabled) => {
                          if (!presetQuery.isSuccess || saveMutation.isPending) {
                            return
                          }
                          const current = ensureDraft()
                          setDraft({
                            ...current,
                            [sectionId]: mapNodes(current[sectionId], id, (n) => ({
                              ...n,
                              enabled,
                            })),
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
      </div>

      {editingNode ? (
        <NodeEditDialog
          node={editingNode}
          previewWorld={previewWorld || null}
          previewActive={previewOpen && previewNode === editingNode.id}
          groupPreviewRunning={previewOpen && previewNode === null}
          previewText={previewTextFor(preview, editingNode.id)}
          previewLoading={previewOpen && previewQuery.isLoading}
          invalidVariables={invalidVariables}
          previewOutdated={isDirty}
          disabled={!presetQuery.isSuccess || saveMutation.isPending}
          onChange={updateEditing}
          onPreviewToggle={() => onPreview(editingNode.id)}
          onClose={() => setEditingId(null)}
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
                预览显示已保存的预设（未保存的改动不包含在内）。
              </p>
              <p className="prompt-preview-stats">
                系统消息 {preview.system_chars} 字符
                {preview.system_warning ? '（超出常见上限，请检查）' : ''}
                {' · '}数据段 {preview.context_chars} 字符
                {preview.context_warning ? '（已按总预算截断，请检查预算配置）' : ''}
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
                  <summary>{message.role === 'system' ? '系统消息' : '用户消息'}</summary>
                  <pre>{String(message.content)}</pre>
                </details>
              ))}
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
          <span className="prompt-tree-error">总预算必须是正整数或留空</span>
        ) : null}
        <label className="prompt-total-budget">
          总预算（数据注入组，留空不限）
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
        <button type="button" onClick={save} disabled={!canSave}>
          {saveMutation.isPending ? '保存中…' : '保存'}
        </button>
        <button
          type="button"
          onClick={() => {
            setDraft(null)
            setSaveError(null)
          }}
          disabled={!isDirty}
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
    return list.reduce((sum, node) => sum + 1 + (node.text === null ? count(node.children) : 0), 0)
  }
  return count(nodes) * 34 + 8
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
    return null // no stat: the node did not render in this entry
  }
  return stat.text
}
