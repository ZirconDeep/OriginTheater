import { useEffect, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api, errorMessage, queryKeys } from '../api/client'
import { isGroup, type PromptTreeNode, type RoundHistoryNode } from '../lib/promptTree'

export type PromptGroup = 'system' | 'context'

function ReferencePicker({
  worldId,
  disabled,
  onInsert,
}: {
  worldId: string | null
  disabled: boolean
  onInsert: (reference: string) => void
}) {
  const treeQuery = useQuery({
    queryKey: queryKeys.tree(worldId ?? ''),
    queryFn: (context) => api.tree(worldId as string, context.signal),
    enabled: worldId !== null,
  })
  if (worldId === null) {
    return (
      <p className="prompt-node-empty">
        在页面上方「预览世界」选择世界后，可在此浏览世界树并点选插入文件引用。
      </p>
    )
  }
  if (treeQuery.isError) {
    return <p className="prompt-tree-error">{errorMessage(treeQuery.error)}</p>
  }
  if (!treeQuery.data) {
    return <p className="prompt-node-empty">世界树加载中…</p>
  }
  return (
    <div className="prompt-reference-picker">
      <p className="prompt-node-empty">点选文件插入引用：</p>
      <ul>
        {treeQuery.data.concepts
          .filter((concept) => !concept.invalid)
          .map((concept) => (
            <li key={concept.path}>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onInsert(`{{path:${concept.path}}}`)}
              >
                {concept.path}
              </button>
            </li>
          ))}
      </ul>
    </div>
  )
}

type ArboristNodeApi = {
  id: string
  isOpen: boolean
  toggle: () => void
}

type ArboristRowProps = {
  node: PromptTreeNode
  nodeApi: ArboristNodeApi
  style: CSSProperties
  dragHandle?: (el: HTMLDivElement | null) => void
  section: PromptGroup
  selectedId: string | null
  previewing: boolean
  disabled: boolean
  onOpen: (id: string) => void
  onQuickPreview: (id: string) => void
  onToggleNode: (section: PromptGroup, id: string, enabled: boolean) => void
}

export function NodeRow({
  node,
  nodeApi,
  style,
  dragHandle,
  section,
  selectedId,
  previewing,
  disabled,
  onOpen,
  onQuickPreview,
  onToggleNode,
}: ArboristRowProps) {
  const selected = node.id === selectedId
  const groupRow = isGroup(node)

  return (
    <div style={style} className="prompt-arborist-row" ref={dragHandle}>
      <div
        className={`prompt-node-row${selected ? ' selected' : ''}${node.enabled ? '' : ' disabled'}`}
      >
        {groupRow ? (
          <button
            type="button"
            className="prompt-fold"
            title={nodeApi.isOpen ? '折叠分组' : '展开分组'}
            aria-label={nodeApi.isOpen ? '折叠分组' : '展开分组'}
            aria-expanded={nodeApi.isOpen}
            onClick={(event) => {
              event.stopPropagation()
              nodeApi.toggle()
            }}
          >
            {nodeApi.isOpen ? '▾' : '▸'}
          </button>
        ) : (
          <span className="prompt-fold prompt-leaf" aria-hidden="true">
            ·
          </span>
        )}
        <button type="button" className="prompt-node-name" onClick={() => onOpen(node.id)}>
          {node.name}
          {node.budget ? <span className="prompt-node-badge">≤{node.budget}</span> : null}
          {groupRow && node.children.length ? (
            <span className="prompt-node-badge">{node.children.length}</span>
          ) : null}
        </button>
        <span className="prompt-node-actions">
          <button
            type="button"
            title="预览此节点展开结果"
            aria-label="预览此节点展开结果"
            className={previewing ? 'active' : ''}
            onClick={(event) => {
              event.stopPropagation()
              onQuickPreview(node.id)
            }}
          >
            ▷
          </button>
          <label title={node.enabled ? '启用' : '禁用'}>
            <input
              type="checkbox"
              aria-label={`启用节点 ${node.name}`}
              checked={node.enabled}
              disabled={disabled}
              onClick={(event) => event.stopPropagation()}
              onChange={(event) => onToggleNode(section, node.id, event.target.checked)}
            />
          </label>
        </span>
      </div>
    </div>
  )
}

/**
 * The node editor as a modal dialog (the cleanup-dialog pattern: Escape and
 * overlay close, role=dialog). Editing lives here so the tree stays a pure
 * outline; the node's own preview rides along for immediate feedback.
 */
export function NodeEditDialog({
  node,
  previewWorld,
  previewActive,
  groupPreviewRunning,
  previewText,
  previewLoading,
  invalidVariables,
  previewOutdated,
  disabled,
  onChange,
  onPreviewToggle,
  onClose,
}: {
  node: PromptTreeNode
  previewWorld: string | null
  previewActive: boolean
  groupPreviewRunning: boolean
  previewText: string | null
  previewLoading: boolean
  invalidVariables: string[]
  previewOutdated: boolean
  disabled: boolean
  onChange: (patch: Partial<PromptTreeNode>) => void
  onPreviewToggle: () => void
  onClose: () => void
}) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return (
    <div className="prompt-dialog-overlay" onClick={onClose}>
      <div
        className="prompt-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={`编辑节点 ${node.name}`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="prompt-dialog-head">
          <h2>{isGroup(node) ? '编辑分组' : '编辑节点'}</h2>
          <button type="button" onClick={onClose} aria-label="关闭编辑" title="关闭编辑（Esc）">
            ✕
          </button>
        </div>

        <div className="prompt-dialog-fields">
          <label>
            名称
            <input
              autoFocus
              value={node.name}
              disabled={disabled}
              onChange={(event) => onChange({ name: event.target.value })}
            />
          </label>
          <label>
            预算（字符，留空不限）
            <input
              value={node.budget === null ? '' : String(node.budget)}
              disabled={disabled}
              onChange={(event) => {
                const raw = event.target.value.trim()
                const parsed = raw === '' ? null : Number(raw)
                onChange({
                  budget:
                    parsed !== null && Number.isInteger(parsed) && parsed > 0 ? parsed : null,
                })
              }}
            />
          </label>
          <label className="prompt-dialog-check">
            <input
              type="checkbox"
              checked={node.enabled}
              disabled={disabled}
              onChange={(event) => onChange({ enabled: event.target.checked })}
            />
            启用
          </label>
        </div>

        {isGroup(node) ? (
          <p className="prompt-dialog-note">
            分组本身不产生文本；它组织子节点并按预算约束其产出。子节点 {node.children.length} 个。
          </p>
        ) : (
          <>
            <label className="prompt-dialog-text">
              文本（支持 {'{{plot.recent}}'}、{'{{world.name}}'} 等变量与 {'{{path:相对路径}}'} 引用）
              <textarea
                rows={12}
                value={node.text ?? ''}
                disabled={disabled}
                onChange={(event) => onChange({ text: event.target.value })}
              />
            </label>
            <ReferencePicker
              worldId={previewWorld}
              disabled={disabled}
              onInsert={(reference) => onChange({ text: (node.text ?? '') + reference })}
            />
            {invalidVariables.length > 0 ? (
              <p className="prompt-node-warning">
                无法识别的变量：{invalidVariables.join('、')}
              </p>
            ) : null}
          </>
        )}

        <div className="prompt-dialog-preview">
          {groupPreviewRunning && !previewActive ? (
            <p className="prompt-node-preview-empty">
              整组预览进行中，结果在页面底部；点击下方按钮可切换为仅预览此节点。
            </p>
          ) : null}
          <button type="button" onClick={onPreviewToggle} aria-pressed={previewActive}>
            {previewActive ? '收起预览' : '预览此节点'}
          </button>
          {previewActive ? (
            previewLoading ? (
              <p className="prompt-node-preview-empty">展开中…</p>
            ) : previewText !== null ? (
              <>
                {previewOutdated ? (
                  <p className="prompt-node-preview-empty">
                    （显示已保存内容，未保存的改动不在内）
                  </p>
                ) : null}
                <pre className="prompt-node-preview">{previewText || '（展开结果为空）'}</pre>
              </>
            ) : (
              <p className="prompt-node-preview-empty">
                该节点在预览中未渲染（可能已禁用），或尚未保存。
              </p>
            )
          ) : null}
        </div>
      </div>
    </div>
  )
}

/** The one engine-owned history node: no text, no children, no drag handle. */
export function HistoryRow({
  node,
  selected,
  disabled,
  onOpen,
  onToggle,
}: {
  node: RoundHistoryNode
  selected: boolean
  disabled: boolean
  onOpen: () => void
  onToggle: (enabled: boolean) => void
}) {
  return (
    <div className="prompt-arborist-row">
      <div
        className={`prompt-node-row prompt-history-row${selected ? ' selected' : ''}${node.enabled ? '' : ' disabled'}`}
      >
        <span className="prompt-fold prompt-leaf" aria-hidden="true">
          ·
        </span>
        <button type="button" className="prompt-node-name" onClick={onOpen}>
          {node.name}
          <span className="prompt-node-badge">引擎节点</span>
          {node.budget ? <span className="prompt-node-badge">≤{node.budget}</span> : null}
        </button>
        <span className="prompt-node-actions">
          <label title={node.enabled ? '启用' : '禁用'}>
            <input
              type="checkbox"
              aria-label={`启用${node.name}`}
              checked={node.enabled}
              disabled={disabled}
              onChange={(event) => onToggle(event.target.checked)}
            />
          </label>
        </span>
      </div>
    </div>
  )
}

/** Name/enabled/budget only: history has no editable text or children. */
export function HistoryEditDialog({
  node,
  budgetText,
  budgetValid,
  disabled,
  onChange,
  onBudgetChange,
  onClose,
}: {
  node: RoundHistoryNode
  budgetText: string
  budgetValid: boolean
  disabled: boolean
  onChange: (patch: Partial<RoundHistoryNode>) => void
  onBudgetChange: (raw: string) => void
  onClose: () => void
}) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  return (
    <div className="prompt-dialog-overlay" onClick={onClose}>
      <div
        className="prompt-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={`编辑历史节点 ${node.name}`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="prompt-dialog-head">
          <h2>编辑本轮历史</h2>
          <button type="button" onClick={onClose} aria-label="关闭编辑" title="关闭编辑（Esc）">
            ✕
          </button>
        </div>

        <div className="prompt-dialog-fields">
          <label>
            名称
            <input
              autoFocus
              value={node.name}
              disabled={disabled}
              onChange={(event) => onChange({ name: event.target.value })}
            />
          </label>
          <label>
            预算（字符，留空不限）
            <input
              value={budgetText}
              disabled={disabled}
              onChange={(event) => onBudgetChange(event.target.value)}
            />
          </label>
          {!budgetValid ? (
            <span className="prompt-tree-error">历史预算必须是正整数或留空</span>
          ) : null}
          <label className="prompt-dialog-check">
            <input
              type="checkbox"
              checked={node.enabled}
              disabled={disabled}
              onChange={(event) => onChange({ enabled: event.target.checked })}
            />
            启用
          </label>
        </div>

        <p className="prompt-dialog-note">
          本轮历史由引擎填充同一剧情轮内已完成交互的原始消息，按预算移出最旧整条；没有可编辑正文或子节点，也不能拖动。
        </p>
      </div>
    </div>
  )
}
