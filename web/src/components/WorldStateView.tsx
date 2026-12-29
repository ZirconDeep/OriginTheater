import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { api, queryKeys, refreshWorld, type TreeConcept } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { buildWorldStateIndex, type WorldStateTreeNode } from '../lib/worldStateIndex'
import { ErrorAlert } from './ErrorAlert'

const INDEX_PATH = 'index.md'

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
}

export function WorldStateView({ worldId, playerSelectionBlocked, stateError }: Props) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const [selected, setSelected] = useState(INDEX_PATH)
  const [rootPath, setRootPath] = useState('')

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
  // A selected file that disappeared falls back to index.md.
  const activePath =
    selected === INDEX_PATH || tree.concepts.some((item) => item.path === selected)
      ? selected
      : INDEX_PATH
  const concept =
    activePath === INDEX_PATH
      ? null
      : (tree.concepts.find((item) => item.path === activePath) ?? null)
  const showIndex = concept === null
  const busy = playerSelectionBlocked || playerMutation.isPending
  const stateIndex = buildWorldStateIndex(tree.concepts)
  const characters = stateIndex.characters
  const roots = rootsQuery.data?.roots ?? []

  let content: ReactNode = null
  if (showIndex) {
    content = (
      <>
        <div className="card-header">
          <h2>index.md</h2>
          <span className="meta">世界状态</span>
        </div>
        <p className="meta">只读视图；修改世界请在导演对话里提出，由 AI 提交变更集。</p>
        <pre className="narrative">{tree.index ?? '（空）'}</pre>
      </>
    )
  } else if (concept !== null) {
    content = (
      <>
        <div className="card-header">
          <h2>{concept.title ?? concept.path}</h2>
          <span className="meta">{conceptTypeLabel(concept)}</span>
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
      <div className="world-state-header">
        <h1>世界状态</h1>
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
            <p className="meta">世界详情</p>
            <ul className="state-tree">
              <li>
                <button
                  type="button"
                  className={stateItemClass(showIndex)}
                  aria-current={showIndex ? 'page' : undefined}
                  onClick={() => setSelected(INDEX_PATH)}
                >
                  <code>index.md</code>
                </button>
              </li>
              <TreeNodes
                nodes={stateIndex.tree}
                selected={activePath}
                onSelect={setSelected}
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
          {content}
        </div>
      </div>
    </div>
  )
}
