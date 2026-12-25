import type { PluginListItem } from '../api/client'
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
  rollbackPending,
  onRollback,
  onReplayStarted,
  plugins,
}: Props) {
  const parentNode = (round.flow ?? []).find((item) => item.node)?.parent ?? null
  // The convenience rollback targets the parent of the round's earliest node,
  // and only when every other rollback rule holds.
  const rollbackTarget =
    parentNode !== null && parentNode !== currentTip && historyReason === null ? parentNode : null
  const narrative = (round.flow ?? []).find((item) => item.part === 'narrative')

  return (
    <article className="round" data-round={round.number}>
      <div className="round-header">
        <h2>第{round.number}轮</h2>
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
      {(round.flow ?? []).map((item) => (
        <div
          key={item.part === 'input' ? item.event_id : `narrative-${round.number}`}
          className="round-flow-item"
        >
          {item.part === 'narrative' ? (
            <>
              <div className="round-narrative">{round.narrative}</div>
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
