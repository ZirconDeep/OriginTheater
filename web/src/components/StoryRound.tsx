import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { api, refreshWorld, type PluginListItem } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { ErrorAlert } from './ErrorAlert'
import { HistoryActions } from './HistoryActions'
import { RewindIcon } from './icons'
import { InputEditor } from './InputEditor'
import { MediaStrip } from './MediaStrip'
import { RoundPluginBar } from './RoundPluginBar'
import { UserInputNote } from './UserInputNote'
import type { components } from '../api/schema'

type Round = components['schemas']['RoundPayload']

type Props = {
  round: Round
  worldId: string
  currentTip: string | null
  /** When set, history actions are blocked for every row. */
  historyReason: string | null
  /** When set, story-channel input editing is blocked. */
  storyEditReason: string | null
  /** When true, in-app narrative editing is disabled (generating/pending/interrupted). */
  narrativeEditBlocked?: boolean
  rollbackPending: boolean
  onRollback: (nodeSha: string) => void
  onReplayStarted: () => void
  plugins: ReadonlyArray<PluginListItem> | undefined
}

/**
 * One story round. The `article.round[data-round]` element is what the story
 * pane and the director thread scroll-sync on, so it must stay the root.
 */
export function StoryRound({
  round,
  worldId,
  currentTip,
  historyReason,
  storyEditReason,
  narrativeEditBlocked = false,
  rollbackPending,
  onRollback,
  onReplayStarted,
  plugins,
}: Props) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const [editing, setEditing] = useState<{ text: string; sha256: string } | null>(null)

  const narrativePath = `plot/round-${String(round.number).padStart(2, '0')}/narrative.md`
  const loadRawMutation = useMutation({
    mutationFn: () => api.readWorldFile(worldId, narrativePath, nextSignal()),
    onSuccess: (file) => setEditing({ text: file.content, sha256: file.sha256 }),
  })
  const saveNarrativeMutation = useMutation({
    mutationFn: ({ text, sha256 }: { text: string; sha256: string }) =>
      api.writeWorldFile(worldId, narrativePath, text, sha256, nextSignal()),
    onSuccess: () => {
      setEditing(null)
      refreshWorld(queryClient, worldId)
    },
  })

  const openEditor = () => {
    loadRawMutation.reset()
    saveNarrativeMutation.reset()
    loadRawMutation.mutate()
  }

  const editDisabled =
    narrativeEditBlocked ||
    editing !== null ||
    loadRawMutation.isPending ||
    saveNarrativeMutation.isPending
  const editTitle = narrativeEditBlocked
    ? '生成中或仍有未结束交互，暂不可编辑正文'
    : editing !== null
      ? '已在编辑中'
      : '编辑本轮正文源文件'

  const parentNode = (round.flow ?? []).find((item) => item.node)?.parent ?? null
  // The convenience rollback targets the parent of the round's earliest node,
  // and only when every other rollback rule holds.
  const rollbackTarget =
    parentNode !== null && parentNode !== currentTip && historyReason === null ? parentNode : null
  const narrative = (round.flow ?? []).find((item) => item.part === 'narrative')

  return (
    <article className="round" data-slot="story-round" data-round={round.number}>
      <div className="round-header">
        <h2>第{round.number}轮</h2>
        <div className="round-header-actions">
          <button
            type="button"
            className="history-action"
            disabled={editDisabled}
            title={editTitle}
            onClick={openEditor}
          >
            {loadRawMutation.isPending ? '加载中…' : '编辑正文'}
          </button>
          {rollbackTarget !== null && (
            <button
              type="button"
              className="history-action icon-button"
              aria-label="回退到本轮之前"
              disabled={rollbackPending}
              title="回退到本轮之前"
              onClick={onRollback.bind(null, rollbackTarget)}
            >
              <RewindIcon />
            </button>
          )}
        </div>
      </div>
      <ErrorAlert error={loadRawMutation.error} prefix="无法加载正文源文件：" />
      {(round.flow ?? []).map((item) => (
        <div
          key={item.part === 'input' ? item.event_id : `narrative-${round.number}`}
          className="round-flow-item"
        >
          {item.part === 'narrative' ? (
            <>
              {editing !== null ? (
                <div className="world-file-editor">
                  <p className="meta"><code>{narrativePath}</code></p>
                  <textarea
                    className="world-file-textarea"
                    aria-label={`编辑第${round.number}轮正文`}
                    rows={12}
                    value={editing.text}
                    disabled={narrativeEditBlocked || saveNarrativeMutation.isPending}
                    onChange={(event) => setEditing({ ...editing, text: event.target.value })}
                  />
                  <ErrorAlert error={saveNarrativeMutation.error} prefix="保存正文失败：" />
                  <div className="world-state-actions">
                    <button
                      type="button"
                      disabled={narrativeEditBlocked || saveNarrativeMutation.isPending || !editing.text.trim()}
                      onClick={() => saveNarrativeMutation.mutate(editing)}
                    >
                      {saveNarrativeMutation.isPending ? '保存中…' : '保存到工作区'}
                    </button>
                    <button
                      type="button"
                      disabled={saveNarrativeMutation.isPending}
                      onClick={() => setEditing(null)}
                    >
                      取消
                    </button>
                  </div>
                </div>
              ) : (
                <div className="round-narrative">{round.narrative}</div>
              )}
              <RoundPluginBar
                worldId={worldId}
                round={round.number}
                interactionId={narrative?.part === 'narrative' ? (narrative.interaction_id ?? null) : null}
                plugins={plugins}
              />
              {narrative?.part === 'narrative' && (
                <MediaStrip
                  media={narrative.media ?? []}
                  worldId={worldId}
                  interactionId={narrative.interaction_id ?? null}
                  pluginData={narrative.plugin_data}
                />
              )}
            </>
          ) : (
            <div className="user-input-line">
              <UserInputNote channel={item.channel} kind={item.kind} text={item.text} />
              {item.node && (
                <InputEditor
                  worldId={worldId}
                  nodeSha={item.node}
                  channel={item.channel}
                  kind={item.kind}
                  text={item.text ?? null}
                  reason={item.channel === 'story' ? storyEditReason : historyReason}
                  onReplayStarted={onReplayStarted}
                />
              )}
            </div>
          )}
          <div className="flow-actions">
            {item.node && (
              <HistoryActions
                worldId={worldId}
                nodeSha={item.node}
                reason={historyReason}
                rollbackReason={item.node === currentTip ? '已是当前节点' : null}
              />
            )}
          </div>
        </div>
      ))}
    </article>
  )
}
