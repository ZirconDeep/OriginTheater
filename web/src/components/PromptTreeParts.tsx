import { useEffect, type CSSProperties } from 'react'
import { useQuery } from '@tanstack/react-query'

import { api, errorMessage, queryKeys, type PromptPreviewResult } from '../api/client'
import {
  containsToolRules,
  isGroup,
  isToolRules,
  type PromptTreeNode,
  type RoundHistoryNode,
} from '../lib/promptTree'

export type PromptGroup = 'system' | 'context'
export type NodeStatEntry = {
  chars: number
  truncated?: boolean
}

function formatLimit(budget: number | null): string {
  return budget === null ? '不限' : String(budget)
}

function formatNodeStat(
  node: PromptTreeNode,
  stat: NodeStatEntry | undefined,
  effectiveEnabled: boolean,
  toolRulesChars?: number,
): { text: string; truncated: boolean } {
  const limit = formatLimit(node.budget)
  if (isToolRules(node)) {
    if (!effectiveEnabled) {
      return { text: '已回退末尾 / 不限', truncated: true }
    }
    const chars = stat ? stat.chars : toolRulesChars
    return {
      text: chars !== undefined ? `${chars} / 不限` : '不限',
      truncated: false,
    }
  }
  if (!effectiveEnabled) {
    return { text: `已禁用 / ${limit}`, truncated: false }
  }
  if (stat) {
    return {
      text: `${stat.chars} / ${limit}${stat.truncated ? ' · 已截断' : ''}`,
      truncated: Boolean(stat.truncated),
    }
  }
  return { text: node.budget === null ? '不限' : `≤${node.budget}`, truncated: false }
}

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
          .filter((concept) => !concept.invalid && concept.raw != null)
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
  effectiveEnabled: boolean
  stat?: NodeStatEntry
  toolRulesChars?: number
  previewing: boolean
  previewDisabled: boolean
  previewDisabledTitle?: string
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
  effectiveEnabled,
  stat,
  toolRulesChars,
  previewing,
  previewDisabled,
  previewDisabledTitle,
  disabled,
  onOpen,
  onQuickPreview,
  onToggleNode,
}: ArboristRowProps) {
  const selected = node.id === selectedId
  const groupRow = isGroup(node)
  const toolRulesRow = isToolRules(node)
  const badge = formatNodeStat(node, stat, effectiveEnabled, toolRulesChars)

  return (
    <div style={style} className="prompt-arborist-row" ref={dragHandle}>
      <div
        className={`prompt-node-row${selected ? ' selected' : ''}${effectiveEnabled ? '' : ' disabled'}${toolRulesRow ? ' prompt-tool-rules-row' : ''}`}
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
          {toolRulesRow ? <span className="prompt-node-badge">引擎节点</span> : null}
          {groupRow && node.children.length ? (
            <span className="prompt-node-badge">{node.children.length}</span>
          ) : null}
        </button>
        <span
          className={`prompt-node-stat${badge.truncated ? ' truncated' : ''}`}
          title="字符数 / 上限（非 token）"
        >
          {badge.text}
        </span>
        <span className="prompt-node-actions">
          <button
            type="button"
            title={previewDisabledTitle ?? '预览此节点展开结果'}
            aria-label="预览此节点展开结果"
            className={previewing ? 'active' : ''}
            disabled={previewDisabled}
            onClick={(event) => {
              event.stopPropagation()
              onQuickPreview(node.id)
            }}
          >
            ▷
          </button>
          {toolRulesRow ? null : (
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
          )}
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
  effectiveEnabled,
  budgetText,
  budgetValid,
  stat,
  toolRulesText,
  previewWorld,
  previewActive,
  previewDisabled,
  previewDisabledTitle,
  previewError,
  groupPreviewRunning,
  previewText,
  previewLoading,
  invalidVariables,
  previewOutdated,
  disabled,
  onChange,
  onBudgetChange,
  onPreviewToggle,
  onClose,
}: {
  node: PromptTreeNode
  effectiveEnabled: boolean
  budgetText: string
  budgetValid: boolean
  stat?: NodeStatEntry
  toolRulesText: string
  previewWorld: string | null
  previewActive: boolean
  previewDisabled: boolean
  previewDisabledTitle?: string
  previewError: string | null
  groupPreviewRunning: boolean
  previewText: string | null
  previewLoading: boolean
  invalidVariables: string[]
  previewOutdated: boolean
  disabled: boolean
  onChange: (patch: Partial<PromptTreeNode>) => void
  onBudgetChange: (raw: string) => void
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

  const toolRulesRow = isToolRules(node)
  const groupRow = isGroup(node)
  const groupHasToolRules = groupRow && containsToolRules(node)
  const toolRulesFallback = toolRulesRow && !effectiveEnabled
  const savedChars = toolRulesFallback ? undefined : toolRulesRow ? (stat?.chars ?? toolRulesText.length) : stat?.chars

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
          <h2>{toolRulesRow ? '工具规则（引擎节点）' : groupRow ? '编辑分组' : '编辑节点'}</h2>
          {toolRulesFallback ? (
            <span className="prompt-dialog-stat">已回退末尾</span>
          ) : savedChars !== undefined ? (
            <span className="prompt-dialog-stat">
              已保存展开：{savedChars} 字符{stat?.truncated ? ' · 已截断' : ''}
            </span>
          ) : null}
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
          {toolRulesRow ? null : (
            <>
              <label>
                上限（字符，留空不限）
                <input
                  value={budgetText}
                  disabled={disabled || groupHasToolRules}
                  onChange={(event) => onBudgetChange(event.target.value)}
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
            </>
          )}
        </div>

        {!toolRulesRow && !budgetValid ? (
          <p className="prompt-tree-error prompt-dialog-note">上限必须是正整数或留空</p>
        ) : null}

        {toolRulesRow ? (
          <>
            <p className="prompt-dialog-note">
              工具规则由引擎提供：可在「系统提示」中拖动调整位置，但不能修改内容、禁用或删除；也不能放进带上限的分组。
            </p>
            {toolRulesFallback ? (
              <p className="prompt-node-warning">
                当前位于禁用分组内，运行时会回退追加到系统提示末尾。
              </p>
            ) : null}
            <label className="prompt-dialog-text">
              内容（只读）
              <textarea className="prompt-dialog-readonly" rows={12} value={toolRulesText} readOnly />
            </label>
          </>
        ) : groupRow ? (
          <p className="prompt-dialog-note">
            分组本身不产生文本；它组织子节点并按上限约束其产出。子节点 {node.children.length} 个。
            {groupHasToolRules ? ' 此分组包含工具规则节点，不能设置上限。' : ''}
          </p>
        ) : (
          <>
            <label className="prompt-dialog-text">
              文本（支持 {'{{plot.recent:8}}'}、{'{{world.name}}'} 等变量与 {'{{path:相对路径}}'} 引用）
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
          <button
            type="button"
            onClick={onPreviewToggle}
            aria-pressed={previewActive}
            disabled={previewDisabled}
            title={previewDisabledTitle}
          >
            {previewActive ? '收起预览' : '预览此节点'}
          </button>
          {previewDisabled && previewDisabledTitle ? (
            <p className="prompt-node-preview-empty">{previewDisabledTitle}</p>
          ) : null}
          {previewActive ? (
            previewLoading ? (
              <p className="prompt-node-preview-empty">展开中…</p>
            ) : previewError ? (
              <p className="prompt-tree-error prompt-dialog-note">{previewError}</p>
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
  historyStats,
  selected,
  disabled,
  onOpen,
  onToggle,
}: {
  node: RoundHistoryNode
  historyStats?: Pick<
    PromptPreviewResult,
    'history_chars' | 'history_enabled' | 'history_available' | 'history_evicted'
  >
  selected: boolean
  disabled: boolean
  onOpen: () => void
  onToggle: (enabled: boolean) => void
}) {
  const limit = formatLimit(node.budget)
  let statText = limit
  let evicted = false
  if (!node.enabled) {
    statText = `已禁用 / ${limit}`
  } else if (historyStats) {
    if (!historyStats.history_available) {
      statText = `未选世界 / ${limit}`
    } else if (!historyStats.history_enabled) {
      statText = `已禁用 / ${limit}`
    } else {
      evicted = historyStats.history_evicted > 0
      statText = `${historyStats.history_chars} JSON / ${limit}${evicted ? ` · 已移出 ${historyStats.history_evicted} 条` : ''}`
    }
  }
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
        </button>
        <span
          className={`prompt-node-stat${evicted ? ' truncated' : ''}`}
          title="紧凑 JSON 字符数 / 上限（非 token）；超限整条移出最旧交互"
        >
          {statText}
        </span>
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
  historyChars,
  disabled,
  onChange,
  onBudgetChange,
  onClose,
}: {
  node: RoundHistoryNode
  budgetText: string
  budgetValid: boolean
  historyChars?: number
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
          {historyChars !== undefined ? (
            <span className="prompt-dialog-stat">已保存：{historyChars} JSON 字符</span>
          ) : null}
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
            上限（JSON 字符，留空不限）
            <input
              value={budgetText}
              disabled={disabled}
              onChange={(event) => onBudgetChange(event.target.value)}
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
          <label className="prompt-dialog-check">
            <input
              type="checkbox"
              checked={node.allow_director_log}
              disabled={disabled}
              onChange={(event) => onChange({ allow_director_log: event.target.checked })}
            />
            允许模型读取系统日志（director.jsonl）
          </label>
        </div>
        {!budgetValid ? (
          <p className="prompt-tree-error prompt-dialog-note">历史上限必须是正整数或留空</p>
        ) : null}

        <p className="prompt-dialog-note">
          本轮历史由引擎填充同一剧情轮内已完成交互的原始消息，按紧凑 JSON 字符数上限移出最旧整条；没有可编辑正文或子节点，也不能拖动。关闭读取系统日志（默认）时，list/read（含子代理）会隐藏并拒绝 plot/round-XX/director.jsonl。
        </p>
      </div>
    </div>
  )
}
