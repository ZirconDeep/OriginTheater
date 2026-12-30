import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { api, queryKeys, refreshWorld, type TreeConcept } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { buildWorldStateIndex, type WorldStateTreeNode } from '../lib/worldStateIndex'
import { ErrorAlert } from './ErrorAlert'
import { ManualChangesPanel } from './ManualChangesPanel'

const INDEX_PATH = 'index.md'
const CHANGES_VIEW = '__manual_changes__'

const TYPE_LABELS: Record<string, string> = {
  Character: '角色',
  Lore: '设定',
  Event: '事件',
  Index: '导航',
}

function conceptTypeLabel(concept: TreeConcept): string {
  if (concept.raw == null) return '非文本文件'
  if (concept.invalid) return '格式无效'
  return concept.type
    ? Object.hasOwn(TYPE_LABELS, concept.type)
      ? TYPE_LABELS[concept.type]
      : concept.type
    : '文件'
}

function stateItemClass(active: boolean): string {
  return active ? 'state-file active' : 'state-file'
}

function TreeNodes({
  nodes,
  selected,
  onSelect,
}: {
  nodes: WorldStateTreeNode[]
  selected: string
  onSelect: (path: string) => void
}): ReactNode {
  return nodes.map((node) =>
    node.type === 'dir' ? (
      <li key={node.path}>
        <details open>
          <summary>
            <code>{node.path}/</code>
          </summary>
          <ul>
            <TreeNodes nodes={node.children} selected={selected} onSelect={onSelect} />
          </ul>
        </details>
      </li>
    ) : (
      <li key={node.concept.path}>
        <button
          type="button"
          className={stateItemClass(node.concept.path === selected)}
          aria-current={node.concept.path === selected ? 'page' : undefined}
          onClick={() => onSelect(node.concept.path)}
        >
          <code>{node.concept.path.split('/').at(-1)}</code>
          {node.concept.invalid && <span className="badge">格式无效</span>}
          {node.concept.raw == null && <span className="badge">非文本</span>}
        </button>
      </li>
    ),
  )
}

type Props = {
  worldId: string
  playerSelectionBlocked: boolean
  stateError: unknown
  manualChangesCount: number
}

export function WorldStateView({
  worldId,
  playerSelectionBlocked,
  stateError,
  manualChangesCount,
}: Props) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const [selected, setSelected] = useState<string | null>(null)
  const [rootPath, setRootPath] = useState('')
  const [editing, setEditing] = useState<{ path: string; content: string; sha256: string } | null>(null)
  const [creating, setCreating] = useState<{ path: string; content: string } | null>(null)
  const [lastWarning, setLastWarning] = useState<{ path: string; message: string } | null>(null)

  const treeQuery = useQuery({
    queryKey: queryKeys.tree(worldId),
    queryFn: ({ signal }) => api.tree(worldId, signal),
  })

  const rootsQuery = useQuery({
    queryKey: queryKeys.externalRoots(worldId),
    queryFn: ({ signal }) => api.externalRoots(worldId, signal),
  })

  const playerMutation = useMutation({
    mutationFn: (entity: string | null) => api.setPlayer(worldId, entity, nextSignal()),
    onSuccess: () => refreshWorld(queryClient, worldId),
  })

  // A grant is created on first need: the model names an outside directory, the
  // read is refused, and the author grants that directory here.
  const grantMutation = useMutation({
    mutationFn: (path: string) => api.addExternalRoot(worldId, path, nextSignal()),
    onSuccess: () => {
      setRootPath('')
      refreshWorld(queryClient, worldId)
    },
  })
  const revokeMutation = useMutation({
    mutationFn: (path: string) => api.removeExternalRoot(worldId, path, nextSignal()),
    onSuccess: () => refreshWorld(queryClient, worldId),
  })
  const saveFileMutation = useMutation({
    mutationFn: ({
      path,
      content,
      sha256,
    }: {
      path: string
      content: string
      sha256: string | null
    }) => api.writeWorldFile(worldId, path, content, sha256, nextSignal()),
    onSuccess: (saved) => {
      setLastWarning(saved.warning ? { path: saved.path, message: saved.warning } : null)
      setSelected(saved.path)
      setEditing(null)
      setCreating(null)
      refreshWorld(queryClient, worldId)
    },
  })
  const deleteFileMutation = useMutation({
    mutationFn: (path: string) => api.deleteWorldFile(worldId, path, nextSignal()),
    onSuccess: () => {
      setLastWarning(null)
      setEditing(null)
      setSelected(INDEX_PATH)
      refreshWorld(queryClient, worldId)
    },
  })
  // The editor starts from the file's bytes on disk, and remembers their hash so
  // saving cannot silently overwrite an external edit made while it is open.
  const loadFileMutation = useMutation({
    mutationFn: (path: string) => api.readWorldFile(worldId, path, nextSignal()),
    onSuccess: (file, path) => {
      setSelected(path)
      setEditing({ path, content: file.content, sha256: file.sha256 })
    },
  })

  const openEditor = (path: string) => {
    saveFileMutation.reset()
    deleteFileMutation.reset()
    loadFileMutation.mutate(path)
  }

  const selectView = (next: string) => {
    if (
      (editing !== null || creating !== null) &&
      !window.confirm('当前有未保存的编辑内容，确定放弃并切换吗？')
    ) {
      return
    }
    saveFileMutation.reset()
    deleteFileMutation.reset()
    loadFileMutation.reset()
    setEditing(null)
    setCreating(null)
    setSelected(next)
  }

  if (treeQuery.isPending) {
    return (
      <p className="meta" role="status">
        正在读取世界状态…
      </p>
    )
  }
  if (treeQuery.error || !treeQuery.data) {
    return <ErrorAlert error={treeQuery.error} prefix="无法读取世界状态：" />
  }

  const tree = treeQuery.data
  const player = tree.player_entity
  // A selected file that disappeared (or cleared changes view) falls back to index.md.
  const effectiveSelected =
    selected ?? (manualChangesCount > 0 ? CHANGES_VIEW : INDEX_PATH)
  const activePath =
    effectiveSelected === CHANGES_VIEW
      ? manualChangesCount > 0
        ? CHANGES_VIEW
        : INDEX_PATH
      : effectiveSelected === INDEX_PATH || tree.concepts.some((item) => item.path === effectiveSelected)
        ? effectiveSelected
        : INDEX_PATH
  const showChanges = activePath === CHANGES_VIEW
  const concept =
    activePath === INDEX_PATH || showChanges
      ? null
      : (tree.concepts.find((item) => item.path === activePath) ?? null)
  const showIndex = !showChanges && concept === null
  const busy = playerSelectionBlocked || playerMutation.isPending
  const fileBusy =
    playerSelectionBlocked ||
    loadFileMutation.isPending ||
    saveFileMutation.isPending ||
    deleteFileMutation.isPending
  const fileDisabledTitle = playerSelectionBlocked ? '生成中或仍待批准/待收尾，暂不可编辑' : undefined
  const activeWarning = lastWarning && lastWarning.path === activePath ? lastWarning.message : null
  const stateIndex = buildWorldStateIndex(tree.concepts)
  const characters = stateIndex.characters
  const roots = rootsQuery.data?.roots ?? []

  const existingPaths = new Set([INDEX_PATH.toLowerCase(), ...tree.concepts.map((item) => item.path.toLowerCase())])

  let content: ReactNode = null
  if (creating !== null) {
    content = (
      <div className="world-file-editor">
        <div className="card-header">
          <h2>新建世界文件</h2>
          <span className="meta">保存到工作区</span>
        </div>
        <p className="meta">支持 .md / .yaml / .json / .txt 等文本文件；保存后需在左侧「未提交修改」中提交后才能继续导演交互。</p>
        <label htmlFor="new-world-file-path">相对路径</label>
        <input
          id="new-world-file-path"
          placeholder="例如 lore/harbor.md 或 characters/hero.yaml"
          value={creating.path}
          disabled={fileBusy}
          onChange={(event) => setCreating({ ...creating, path: event.target.value })}
        />
        <label htmlFor="new-world-file-content">文件内容</label>
        <textarea
          id="new-world-file-content"
          className="world-file-textarea"
          rows={14}
          value={creating.content}
          disabled={fileBusy}
          onChange={(event) => setCreating({ ...creating, content: event.target.value })}
        />
        <ErrorAlert error={saveFileMutation.error} prefix="保存失败：" />
        <div className="world-state-actions">
          <button
            type="button"
            disabled={fileBusy || !creating.path.trim()}
            title={fileDisabledTitle}
            onClick={() => {
              const targetPath = creating.path.trim()
              if (
                existingPaths.has(targetPath.toLowerCase()) &&
                !window.confirm(`${targetPath} 已存在，确定覆盖它吗？`)
              ) {
                return
              }
              saveFileMutation.mutate({ path: targetPath, content: creating.content, sha256: null })
            }}
          >
            {saveFileMutation.isPending ? '保存中…' : '保存到工作区'}
          </button>
          <button type="button" disabled={saveFileMutation.isPending} onClick={() => setCreating(null)}>
            取消
          </button>
        </div>
      </div>
    )
  } else if (editing !== null && editing.path === activePath) {
    content = (
      <div className="world-file-editor">
        <div className="card-header">
          <h2>编辑 {editing.path}</h2>
          <span className="meta">保存到工作区</span>
        </div>
        <p className="meta">保存会写入工作区，需在左侧「未提交修改」中提交后才能继续导演交互。</p>
        <textarea
          className="world-file-textarea"
          aria-label={`编辑 ${editing.path}`}
          rows={18}
          value={editing.content}
          disabled={fileBusy}
          onChange={(event) => setEditing({ ...editing, content: event.target.value })}
        />
        <ErrorAlert error={saveFileMutation.error} prefix="保存失败：" />
        <div className="world-state-actions">
          <button
            type="button"
            disabled={fileBusy}
            title={fileDisabledTitle}
            onClick={() =>
              saveFileMutation.mutate({
                path: editing.path,
                content: editing.content,
                sha256: editing.sha256,
              })
            }
          >
            {saveFileMutation.isPending ? '保存中…' : '保存到工作区'}
          </button>
          <button type="button" disabled={saveFileMutation.isPending} onClick={() => setEditing(null)}>
            取消
          </button>
        </div>
      </div>
    )
  } else if (showIndex) {
    content = (
      <>
        <div className="card-header">
          <h2>index.md</h2>
          <div className="world-state-actions">
            <span className="meta">世界状态</span>
            <button
              type="button"
              disabled={fileBusy}
              title={fileDisabledTitle}
              onClick={() => openEditor(INDEX_PATH)}
            >
              编辑
            </button>
          </div>
        </div>
        {activeWarning && <p className="meta">格式提示（不阻止提交）：{activeWarning}</p>}
        <pre className="narrative">{tree.index ?? '（空）'}</pre>
      </>
    )
  } else if (showChanges) {
    content = (
      <ManualChangesPanel worldId={worldId} count={manualChangesCount} />
    )
  } else if (concept !== null) {
    content = (
      <>
        <div className="card-header">
          <h2>{concept.title ?? concept.path}</h2>
          <div className="world-state-actions">
            <span className="meta">{conceptTypeLabel(concept)}</span>
            {concept.raw != null && (
              <button
                type="button"
                disabled={fileBusy}
                title={fileDisabledTitle}
                onClick={() => openEditor(concept.path)}
              >
                编辑
              </button>
            )}
            <button
              type="button"
              disabled={fileBusy}
              title={fileDisabledTitle}
              onClick={() => {
                if (window.confirm(`确定从工作区删除 ${concept.path} 吗？`)) {
                  deleteFileMutation.mutate(concept.path)
                }
              }}
            >
              删除文件
            </button>
          </div>
        </div>
        <p className="meta">
          <code>{concept.path}</code>
          {concept.description ? ` · ${concept.description}` : ''}
        </p>
        {concept.invalid && (
          <p className="error" role="alert">
            格式或元信息无效：文件仍可查看，但不会作为概念注入。
          </p>
        )}
        {activeWarning && <p className="meta">格式提示（不阻止提交）：{activeWarning}</p>}
        <ErrorAlert error={deleteFileMutation.error} prefix="删除失败：" />
        {concept.raw == null ? (
          <p className="meta">非文本文件，不展示内容。</p>
        ) : (
          <pre className="narrative">{concept.raw}</pre>
        )}
      </>
    )
  }

  return (
    <div className="world-state-view">
      <div className="world-state-header card-header">
        <h1>世界状态</h1>
        <button
          type="button"
          onClick={() => refreshWorld(queryClient, worldId)}
          disabled={treeQuery.isFetching}
        >
          刷新
        </button>
      </div>

      <div className="world-state-body">
        <aside className="world-state-index" aria-label="世界状态索引">
          <div className="world-state-side-head">
            <Link to={`/worlds/${worldId}`}>← 返回剧情</Link>
            <span className="meta">
              {player ? `玩家角色：${player}` : '尚未指定玩家角色'}
            </span>
            <ErrorAlert error={playerMutation.error} />
          </div>

          {manualChangesCount > 0 && (
            <div className="state-section">
              <button
                type="button"
                className={
                  showChanges
                    ? 'state-file state-file-changes active'
                    : 'state-file state-file-changes'
                }
                aria-current={showChanges ? 'page' : undefined}
                onClick={() => selectView(CHANGES_VIEW)}
              >
                <span aria-hidden="true">●</span>
                <span>未提交修改</span>
                <span className="badge">{manualChangesCount}</span>
              </button>
            </div>
          )}

          <details className="state-section" open>
            <summary>角色列表（{characters.length}）</summary>
            <ul className="state-tree">
              {characters.map((entity) => {
                const current = entity.id === player
                return (
                  <li key={entity.id}>
                    <button
                      type="button"
                      className={stateItemClass(current)}
                      disabled={busy}
                      aria-pressed={current}
                      title={
                        busy
                          ? '生成中或仍待批准/待收尾，暂不可切换'
                          : current
                            ? '再点一次取消玩家角色'
                            : '设为玩家角色'
                      }
                      onClick={() => playerMutation.mutate(current ? null : entity.id)}
                    >
                      <span aria-hidden="true">{current ? '●' : '○'}</span>
                      <code>{entity.title}</code>
                      <span className="meta">
                        {entity.id}
                        {entity.members.length > 1 ? `（${entity.members.length} 个文件）` : ''}
                      </span>
                    </button>
                  </li>
                )
              })}
              {characters.length === 0 && (
                <li className="meta">还没有角色；可以先用导演对话创建。</li>
              )}
            </ul>
          </details>

          <div className="state-section">
            <div className="state-section-head">
              <p className="meta">世界详情</p>
              <button
                type="button"
                className="history-action"
                disabled={fileBusy}
                title={fileDisabledTitle}
                onClick={() => {
                  if (
                    editing !== null &&
                    !window.confirm('当前有未保存的编辑内容，确定放弃并新建文件吗？')
                  ) {
                    return
                  }
                  saveFileMutation.reset()
                  deleteFileMutation.reset()
                  setEditing(null)
                  setCreating({ path: '', content: '' })
                }}
              >
                + 新建文件
              </button>
            </div>
            <ul className="state-tree">
              <li>
                <button
                  type="button"
                  className={stateItemClass(showIndex)}
                  aria-current={showIndex ? 'page' : undefined}
                  onClick={() => selectView(INDEX_PATH)}
                >
                  <code>index.md</code>
                </button>
              </li>
              <TreeNodes
                nodes={stateIndex.tree}
                selected={activePath}
                onSelect={selectView}
              />
            </ul>
            {tree.concepts.length === 0 && (
              <p className="meta">世界还没有沉淀概念；可以先用导演对话创建角色与设定。</p>
            )}
          </div>

          <details className="state-section">
            <summary>外部只读目录（{roots.length}）</summary>
            <p className="meta">
              模型默认只能读世界内的文件。需要参考世界外的资料时，在这里授权一个绝对路径目录；
              授权只读、只对当前世界生效，随时可以移除。
            </p>
            <ul className="external-root-list">
              {roots.map((root) => (
                <li key={root} className="external-root-item">
                  <code>{root}</code>
                  <button
                    type="button"
                    className="history-action"
                    disabled={revokeMutation.isPending}
                    onClick={() => revokeMutation.mutate(root)}
                  >
                    移除
                  </button>
                </li>
              ))}
              {rootsQuery.isPending && <li className="meta">正在加载授权目录…</li>}
              {!rootsQuery.isPending && !rootsQuery.error && roots.length === 0 && (
                <li className="meta">还没有授权目录。</li>
              )}
            </ul>
            <form
              className="external-root-form"
              onSubmit={(event) => {
                event.preventDefault()
                const path = rootPath.trim()
                if (path) {
                  grantMutation.mutate(path)
                }
              }}
            >
              <input
                aria-label="要授权的外部目录"
                placeholder={'例如 D:\\notes'}
                value={rootPath}
                onChange={(event) => setRootPath(event.target.value)}
                disabled={grantMutation.isPending}
              />
              <button type="submit" disabled={!rootPath.trim() || grantMutation.isPending}>
                授权
              </button>
            </form>
            <ErrorAlert error={grantMutation.error ?? revokeMutation.error ?? rootsQuery.error} />
          </details>
        </aside>

        <div className="world-state-content">
          <ErrorAlert error={stateError} prefix="无法读取运行状态：" />
          <ErrorAlert error={loadFileMutation.error} prefix="无法读取文件内容：" />
          {content}
        </div>
      </div>
    </div>
  )
}
