import { useMutation } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode, type RefObject } from 'react'
import { Link } from 'react-router-dom'

import { api, apiErrorDetails, type ChangeSetPayload, type DirectorEvent, type RunState } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { buildDirectorThreadModel, type RoundGroup } from '../lib/directorThread'
import { isLiveTextCovered, isLiveToolCovered } from '../lib/liveOverlay'
import { interactionBlocks, interactionNo, toolCallKey, toolResults } from '../lib/toolTrail'
import { type DisplayPrefs } from '../hooks/useDisplayPrefs'
import { ErrorAlert } from './ErrorAlert'
import { HistoryActions } from './HistoryActions'
import { InputEditor } from './InputEditor'
import { ChangeSetCard } from './ChangeSetCard'
import { changeSetLabel, opLabel } from './changeSetDisplay'
import { ToolLine } from './ToolLine'
import { UnifiedDiff } from './UnifiedDiff'
import { UserInputNote } from './UserInputNote'

type Props = {
  worldId: string
  run: RunState | undefined
  statusError: unknown
  messages: DirectorEvent[] | undefined
  messagesError: unknown
  threadRef: RefObject<HTMLDivElement | null>
  prefs: DisplayPrefs
  historyReason: string | null
  currentTip: string | null
  onPrefsChange: (patch: Partial<DisplayPrefs>) => void
  onChanged: () => void
  onReplayStarted: () => void
}

function shortId(value: string | null | undefined): string {
  return value ? value.slice(0, 8) : '--------'
}

function excerpt(text: string, limit = 60): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  if (flat.length <= limit) {
    return flat
  }
  return `…${flat.slice(-limit)}`
}

function eventLabel(item: DirectorEvent, pendingChangeSet: ChangeSetPayload | null): string {
  if (item.event === 'user') {
    if (item.channel === 'director') return '你'
    return '剧情输入'
  }
  if (item.event === 'assistant') return '导演'
  if (item.event === 'model_reply') return '过程说明'
  if (item.event === 'change_set') {
    return pendingChangeSet !== null && pendingChangeSet.change_set_id === item.change_set_id
      ? `${changeSetLabel(item.change_kind)} · 待批准`
      : changeSetLabel(item.change_kind)
  }
  if (item.event === 'approved') return '已批准'
  if (item.event === 'rejected') return '已拒绝'
  if (item.event === 'failed') return '生成失败'
  if (item.event === 'manual_edit') return '手动修改'
  return item.event
}

function EntryBody({
  item,
  pendingChangeSet,
  busy,
  prefs,
  onPrefsChange,
  onApprove,
  onReject,
  editControl,
}: {
  item: DirectorEvent
  pendingChangeSet: ChangeSetPayload | null
  busy: boolean
  prefs: DisplayPrefs
  onPrefsChange: (patch: Partial<DisplayPrefs>) => void
  onApprove: () => void
  onReject: () => void
  editControl: ReactNode
}) {
  if (item.event === 'user') {
    return (
      <div className="user-input-line">
        <UserInputNote channel={item.channel} kind={item.kind} text={item.text} />
        {editControl}
      </div>
    )
  }
  if (item.event === 'assistant') {
    return <>{item.text ? <p className="chat-director">{item.text}</p> : null}</>
  }
  if (item.event === 'model_reply') {
    return (
      <>
        {item.text ? <p className="chat-director">{item.text}</p> : null}
        {item.reasoning ? (
          <details className="live-reasoning">
            <summary>
              思考过程
              <span className="meta"> · {excerpt(item.reasoning)}</span>
            </summary>
            <pre className="narrative">{item.reasoning}</pre>
          </details>
        ) : null}
      </>
    )
  }
  if (item.event === 'change_set') {
    if (pendingChangeSet && pendingChangeSet.change_set_id === item.change_set_id) {
      return (
        <ChangeSetCard
          pending={pendingChangeSet}
          busy={busy}
          prefs={prefs}
          onPrefsChange={onPrefsChange}
          onApprove={onApprove}
          onReject={onReject}
        />
      )
    }
    const files = item.files ?? []
    const warnings = item.warnings ?? []
    return (
      <>
        {item.text ? <p className="director-text">{item.text}</p> : null}
        <details className="change-set-file">
          <summary>
            {files.length} 个文件 · {shortId(item.change_set_id)}
          </summary>
          <ul className="change-set-summary">
            {files.map((file) => (
              <li key={file.path}>
                <code>{file.path}</code> · {file.op ?? '修改'}
              </li>
            ))}
          </ul>
        </details>
        {warnings.length > 0 && (
          <ul className="change-set-warnings">
            {warnings.map((warning, index) => (
              <li key={`${index}:${warning}`} className="meta">
                {warning}
              </li>
            ))}
          </ul>
        )}
      </>
    )
  }
  if (item.event === 'approved') {
    return (
      <p className="meta">
        已批准（{shortId(item.change_set_id)}
        {item.auto ? ' · 自动' : ''}）
      </p>
    )
  }
  if (item.event === 'rejected') {
    return (
      <p className="meta">
        已拒绝（{shortId(item.change_set_id)}）
      </p>
    )
  }
  if (item.event === 'failed') {
    return (
      <>
        <p className="error" role="alert">
          生成失败：{item.error?.cause ?? 'unknown'}
          {item.error?.message ? ` — ${item.error.message}` : ''}
        </p>
        {item.text ? <p className="chat-director">{item.text}</p> : null}
        {item.reasoning ? (
          <details className="live-reasoning">
            <summary>
              思考过程（已中断）
              {excerpt(item.reasoning) && (
                <span className="meta"> · {excerpt(item.reasoning)}</span>
              )}
            </summary>
            <pre className="narrative">{item.reasoning}</pre>
          </details>
        ) : null}
      </>
    )
  }
  if (item.event === 'manual_edit') {
    const files = item.files ?? []
    return (
      <>
        {item.text ? <p className="change-set-note">{item.text}</p> : null}
        {files.map((file) => (
          <details key={file.path} className="change-set-file">
            <summary>
              <code>{file.path}</code>{' '}
              <span className="meta">· {opLabel(file.op)}</span>
            </summary>
            <UnifiedDiff diff={file.diff ?? ''} />
          </details>
        ))}
      </>
    )
  }
  return null
}

function LiveOverlay({
  live,
  messages,
}: {
  live: RunState['live']
  messages: DirectorEvent[]
}) {
  if (!live) {
    return null
  }
  // The persisted thread wins as soon as it covers what the live payload
  // shows. The server drops `live` when nothing is running, so that is the
  // only reconciliation left to do here.
  const covered = isLiveTextCovered(live, messages)
  const text = covered ? '' : live.text
  const reasoning = covered ? '' : live.reasoning
  const preparing = !covered && live.preparing
  const tools = (live.tools ?? []).filter((tool) => !isLiveToolCovered(live, tool, messages))
  const empty =
    text === '' &&
    reasoning === '' &&
    tools.length === 0 &&
    !preparing
  if (empty) {
    return null
  }
  return (
    <div className="director-live" aria-live="polite">
      <p className="director-entry-label">实时</p>
      {text !== '' && <p className="chat-director live-text">{text}</p>}
      {reasoning !== '' && (
        <details className="live-reasoning">
          <summary>
            思考过程
            <span className="meta"> · {excerpt(reasoning)}</span>
          </summary>
          <pre className="narrative">{reasoning}</pre>
        </details>
      )}
      {tools.map((tool) => (
        <div
          className={tool.done && !tool.ok ? 'tool-line failed' : 'tool-line'}
          key={`${tool.step}:${tool.call_id}`}
        >
          <code>
            {tool.name ?? '工具'}
            {tool.path ? ` ${tool.path}` : ''}
          </code>
          <span className="meta">
            {' '}
            {!tool.done ? '执行中' : tool.ok ? '完成' : '失败'}
          </span>
          {tool.summary && (
            <span className="meta"> · {tool.summary}</span>
          )}
        </div>
      ))}
      {preparing && <p className="meta">正在准备变更集…</p>}
    </div>
  )
}

function RoundBlock({
  worldId,
  historyReason,
  currentTip,
  group,
  pendingChangeSet,
  busy,
  prefs,
  onPrefsChange,
  onApprove,
  onReject,
  onReplayStarted,
  directorEditReason,
  storyEditReason,
}: {
  worldId: string
  historyReason: string | null
  currentTip: string | null
  group: RoundGroup
  pendingChangeSet: ChangeSetPayload | null
  busy: boolean
  prefs: DisplayPrefs
  onPrefsChange: (patch: Partial<DisplayPrefs>) => void
  onApprove: () => void
  onReject: () => void
  onReplayStarted: () => void
  directorEditReason: string | null
  storyEditReason: string | null
}) {
  return (
    <section className="director-round" data-round={group.round ?? undefined}>
      <div className="director-round-header">
        <h3>{group.round !== null ? `第${group.round}轮` : '导演交互'}</h3>
      </div>
      {interactionBlocks(group.items).map((block) => {
        const ordinal = interactionNo(block.entries)
        const results = toolResults(block.entries)
        return (
          <div className="director-interaction" key={block.interactionId}>
            {ordinal !== null && (
              <p className="director-interaction-label">第{ordinal}次交互</p>
            )}
            {block.entries.map((item) => {
              if (item.event === 'tool_result') {
                // Folded into the line of the call it answers.
                return null
              }
              if (item.event === 'tool_call') {
                return (
                  <div className="director-entry tool-entry" key={item.event_id}>
                    <ToolLine call={item} result={results.get(toolCallKey(item))} />
                  </div>
                )
              }
              const editable = item.event === 'user' && item.node !== null
              const editReason = item.channel === 'director' ? directorEditReason : storyEditReason
              const editControl =
                editable && item.node ? (
                  <InputEditor
                    worldId={worldId}
                    nodeSha={item.node}
                    channel={item.channel ?? 'story'}
                    kind={item.kind ?? 'player_action'}
                    text={item.text ?? null}
                    reason={editReason}
                    onReplayStarted={onReplayStarted}
                  />
                ) : null
              return (
                <div className="director-entry" key={item.event_id}>
                  <p className="director-entry-label">{eventLabel(item, pendingChangeSet)}</p>
                  <EntryBody
                    item={item}
                    pendingChangeSet={pendingChangeSet}
                    busy={busy}
                    prefs={prefs}
                    onPrefsChange={onPrefsChange}
                    onApprove={onApprove}
                    onReject={onReject}
                    editControl={editControl}
                  />
                  {item.event === 'user' && item.node && (
                    <div className="flow-actions">
                      <HistoryActions
                        worldId={worldId}
                        nodeSha={item.node}
                        reason={historyReason}
                        rollbackReason={item.node === currentTip ? '已是当前节点' : null}
                      />
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )
      })}
      {group.includePending && pendingChangeSet !== null && (
        <div className="director-entry">
          {typeof pendingChangeSet.interaction_no === 'number' && (
            <p className="director-interaction-label">第{pendingChangeSet.interaction_no}次交互</p>
          )}
          <p className="director-entry-label">
            {changeSetLabel(pendingChangeSet.change_kind)} · 待批准
          </p>
          <ChangeSetCard
            pending={pendingChangeSet}
            busy={busy}
            prefs={prefs}
            onPrefsChange={onPrefsChange}
            onApprove={onApprove}
            onReject={onReject}
          />
        </div>
      )}
    </section>
  )
}

function ConflictRecovery({
  reason,
  paths,
  onRetry,
}: {
  reason: 'stale' | 'workspace_dirty'
  paths: string[]
  onRetry: () => void
}) {
  return (
    <div className="conflict-recovery">
      <p role="alert">
        {reason === 'stale'
          ? '变更集生成后，它将要触碰的内容发生了变化，批准已暂停。'
          : '世界工作区存在未提交改动，批准已暂停。'}
      </p>
      {paths.length > 0 && (
        <p className="meta">
          不一致的路径：
          {paths.map((path) => (
            <code key={path}>{path}</code>
          ))}
        </p>
      )}
      <p className="meta">请先在外部处理工作区改动，然后重新尝试批准。</p>
      <div className="actions">
        <button type="button" onClick={onRetry}>
          重新尝试批准
        </button>
      </div>
    </div>
  )
}

export function DirectorPanel({
  worldId,
  run,
  statusError,
  messages,
  messagesError,
  threadRef,
  prefs,
  historyReason,
  currentTip,
  onPrefsChange,
  onChanged,
  onReplayStarted,
}: Props) {
  const nextSignal = useUnmountAbortSignal()
  const [message, setMessage] = useState('')
  const [errorScope, setErrorScope] = useState<{
    operation: 'approve' | 'reject' | 'cancel' | 'send'
    changeSetId: string | null
  } | null>(null)

  const setErrorScopeFor = (
    operation: 'approve' | 'reject' | 'cancel' | 'send',
    changeSetId: string | null,
  ) => {
    setErrorScope({ operation, changeSetId })
  }

  const approveMutation = useMutation({
    mutationFn: (changeSetId: string) => api.approve(worldId, changeSetId, nextSignal()),
    onMutate: (changeSetId) => setErrorScopeFor('approve', changeSetId),
    onSuccess: () => {
      setErrorScope(null)
      onChanged()
    },
  })
  const rejectMutation = useMutation({
    mutationFn: (changeSetId: string) => api.reject(worldId, changeSetId, nextSignal()),
    onMutate: (changeSetId) => setErrorScopeFor('reject', changeSetId),
    onSuccess: () => {
      setErrorScope(null)
      onChanged()
    },
  })
  const cancelMutation = useMutation({
    mutationFn: () => api.cancel(worldId, nextSignal()),
    onMutate: () => setErrorScopeFor('cancel', null),
    onSuccess: () => {
      setErrorScope(null)
      onChanged()
    },
  })
  const sendMutation = useMutation({
    mutationFn: (text: string) => api.sendMessage(worldId, text, nextSignal()),
    onMutate: () => setErrorScopeFor('send', null),
    onSuccess: () => {
      setErrorScope(null)
      setMessage('')
      onChanged()
    },
  })

  const pendingChangeSet = run?.pending_change_set ?? null
  const pendingId = pendingChangeSet?.change_set_id ?? null
  const threadBusy = run?.busy ?? false
  useEffect(() => {
    const element = threadRef.current
    if (element) {
      element.scrollTop = element.scrollHeight
    }
  }, [threadRef, messages?.length, pendingId, threadBusy])

  if (!run) {
    if (statusError) {
      return (
        <section className="director-panel">
          <h2>导演界面</h2>
          <ErrorAlert error={statusError} prefix="无法读取运行状态：" />
        </section>
      )
    }
    return (
      <section className="director-panel">
        <h2>导演界面</h2>
        <p className="meta" role="status">
          正在加载状态…
        </p>
      </section>
    )
  }

  const isPanelBusy =
    approveMutation.isPending ||
    rejectMutation.isPending ||
    sendMutation.isPending ||
    cancelMutation.isPending
  const busy = run.busy || isPanelBusy
  const approveMatchesPending =
    errorScope?.operation === 'approve' && errorScope.changeSetId === pendingId && pendingId !== null
  const approveDetails = approveMatchesPending ? apiErrorDetails(approveMutation.error) : null
  const rawReason = approveDetails?.reason ?? null
  const approveConflictReason: 'stale' | 'workspace_dirty' | null =
    rawReason === 'stale' || rawReason === 'workspace_dirty' ? rawReason : null
  const panelError =
    errorScope?.operation === 'reject' && errorScope.changeSetId === pendingId
      ? rejectMutation.error
      : errorScope?.operation === 'send'
        ? sendMutation.error
        : errorScope?.operation === 'cancel'
          ? cancelMutation.error
          : approveMatchesPending
            ? approveMutation.error
            : null
  const creative = run.mode === 'creative'
  const hasOpenInteraction = run.interaction_id != null
  const hasManualChanges = run.manual_changes_count > 0
  const isInterrupted = hasOpenInteraction && !run.busy && pendingChangeSet === null
  const directorEditReason =
    historyReason ?? (creative ? null : '沉浸模式下不能编辑导演对话')
  const storyEditReason =
    historyReason ?? (creative ? '创作模式下剧情输入已改为玩家行动草稿，不能编辑重发' : null)
  const items = messages ?? []
  const thread = buildDirectorThreadModel(items, pendingChangeSet)
  const groups = thread.groups
  const headerLabel = thread.headerLabel
  const statusLabel = run.cancelling
    ? '正在取消'
    : run.busy
      ? '生成中'
      : pendingChangeSet !== null
        ? '待批准'
        : isInterrupted
          ? '待收尾'
          : creative
            ? ''
            : '只读'

  return (
    <section className="director-panel">
      <div className="card-header">
        <span className="meta">{statusLabel}</span>
        <span className="meta">{headerLabel}</span>
        {(run.busy || pendingChangeSet !== null || hasOpenInteraction) && (
          <button
            type="button"
            className="cancel-run"
            disabled={
              run.cancelling ||
              cancelMutation.isPending ||
              approveMutation.isPending ||
              rejectMutation.isPending
            }
            onClick={() => cancelMutation.mutate()}
          >
            {run.cancelling ? '正在取消' : '取消'}
          </button>
        )}
      </div>

      <ErrorAlert error={statusError} prefix="无法刷新运行状态：" />
      {isInterrupted && (
        <p className="error" role="alert">
          本次交互未能完成收尾，请点击「取消」关闭后重试。
        </p>
      )}

      <div className="director-thread" ref={threadRef}>
        <ErrorAlert error={messagesError} prefix="无法读取导演对话：" />
        {items.length === 0 && pendingChangeSet === null && (
          <p className="meta">
            {creative
              ? '还没有对话。可以问导演问题、讨论剧情，或明确要求推进下一轮。'
              : '还没有导演交互记录。'}
          </p>
        )}
        {groups.map((group) => (
          <RoundBlock
            key={group.round ?? 'none'}
            worldId={worldId}
            historyReason={historyReason}
            currentTip={currentTip}
            group={group}
            pendingChangeSet={pendingChangeSet}
            busy={busy}
            prefs={prefs}
            onPrefsChange={onPrefsChange}
            onApprove={() => pendingChangeSet && approveMutation.mutate(pendingChangeSet.change_set_id)}
            onReject={() => pendingChangeSet && rejectMutation.mutate(pendingChangeSet.change_set_id)}
            onReplayStarted={onReplayStarted}
            directorEditReason={directorEditReason}
            storyEditReason={storyEditReason}
          />
        ))}
        {run.busy && <p className="meta director-thinking">导演思考中…</p>}
        <LiveOverlay live={run.live} messages={items} />
      </div>

      <div className="director-input">
        <label className="visually-hidden" htmlFor="director-message">
          和导演说点什么
        </label>
        {creative && hasManualChanges && (
          <p className="meta" role="status">
            工作区有未提交的手动修改，请先
            <Link to={`/worlds/${worldId}/state`}>前往「世界状态」提交或放弃</Link>
            。
          </p>
        )}
        <div className="director-input-row">
          <textarea
            id="director-message"
            rows={2}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            disabled={busy || !creative || pendingChangeSet !== null || hasOpenInteraction || hasManualChanges}
            placeholder={
              !creative
                ? '沉浸模式只读：推进请在剧情输入区进行，修改需先切换到创作模式'
                : pendingChangeSet !== null
                  ? '先批准或拒绝当前变更集，再继续对话'
                  : isInterrupted
                    ? '本次交互未完成收尾，请先点击上方「取消」关闭'
                    : hasManualChanges
                      ? '工作区有未提交的手动修改，请先前往「世界状态」提交或放弃'
                      : '讨论剧情，或明确要求推进下一轮…'
            }
          />
          <button
            type="button"
            className="director-send"
            aria-label="发送"
            title="发送"
            disabled={
              busy || !creative || pendingChangeSet !== null || hasOpenInteraction || hasManualChanges || !message.trim()
            }
            onClick={() => sendMutation.mutate(message.trim())}
          >
            ↑
          </button>
        </div>
      </div>

      {approveConflictReason && (
        <ConflictRecovery
          reason={approveConflictReason}
          paths={approveDetails?.paths ?? []}
          onRetry={() => pendingChangeSet && approveMutation.mutate(pendingChangeSet.change_set_id)}
        />
      )}

      <ErrorAlert error={panelError} />
    </section>
  )
}
