import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import { Link } from 'react-router-dom'

import { api, historyErrorMessage, queryKeys, refreshWorld, type Trigger } from '../api/client'
import { DirectorPanel } from '../components/DirectorPanel'
import { ErrorAlert } from '../components/ErrorAlert'
import { StoryRound } from '../components/StoryRound'
import { WorldHistoryView } from '../components/WorldHistoryView'
import { WorldStateView } from '../components/WorldStateView'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { useRun } from '../hooks/useRun'
import { useDisplayPrefs } from '../hooks/useDisplayPrefs'
import { confirmRollback, useAfterHistoryChange } from '../hooks/useHistoryChange'
import { useHistoryGate } from '../hooks/useHistoryGate'
import { usePlugins } from '../hooks/usePlugins'
import {
  playerActionDraftForSave,
  playerActionDraftReady,
  storyTrigger,
} from '../lib/storyAction'

const MIN_SIDEBAR_WIDTH = 64
const MIN_STORY_WIDTH = 96
const DIVIDER_WIDTH = 24
const SYNC_MARGIN = 16
const SYNC_SUPPRESS_MS = 150

function clampSidebarWidth(width: number, pageWidth: number): number {
  const max = Math.max(MIN_SIDEBAR_WIDTH, pageWidth - DIVIDER_WIDTH - MIN_STORY_WIDTH)
  return Math.min(max, Math.max(MIN_SIDEBAR_WIDTH, width))
}

function visibleIn(rect: DOMRect, top: number, bottom: number): boolean {
  return rect.bottom > top && rect.top < bottom
}

type Props = {
  worldId: string
  opened: boolean
  openError: string | null
  view: 'story' | 'state' | 'history'
}

export function StoryPage({ worldId, opened, openError, view }: Props) {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const { prefs, update } = useDisplayPrefs(worldId)
  // The local edit of the stored player-action draft. `null` means "show the
  // server draft"; tagging the edit with its world makes a world switch fall
  // back to the new world's draft without an effect.
  const [playerActionEdit, setPlayerActionEdit] = useState<{ worldId: string; text: string } | null>(null)
  const [actionSaveWorld, setActionSaveWorld] = useState<string | null>(null)
  const [dragRightWidth, setDragRightWidth] = useState<number | null>(null)
  const pageRef = useRef<HTMLElement>(null)
  const storyRoundsRef = useRef<HTMLDivElement>(null)
  const sidebarRef = useRef<HTMLElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const suppressSyncUntil = useRef(0)
  const syncFrame = useRef<number | null>(null)
  const syncSource = useRef<'story' | 'thread' | null>(null)

  // The director rail lives on the story view only; state and history are
  // full-width, so they never mount it and never poll the thread.
  const withRail = view === 'story'

  const storyQuery = useQuery({
    queryKey: queryKeys.story(worldId),
    queryFn: ({ signal }) => api.story(worldId, signal),
    enabled: opened && withRail,
  })

  const runQuery = useRun(worldId, opened)
  const historyGate = useHistoryGate(worldId, opened)
  const mode = runQuery.data?.mode ?? storyQuery.data?.mode ?? 'creative'

  const generating = runQuery.data?.busy ?? false

  const messagesQuery = useQuery({
    queryKey: queryKeys.directorEvents(worldId),
    queryFn: ({ signal }) => api.directorEvents(worldId, signal),
    enabled: opened && withRail,
  })

  // The story textarea edits the round's player-action draft. In creative
  // mode this is only ever loaded/saved here; in immersive mode the same
  // draft seeds the input that auto-triggers the single director generation.
  const playerActionQuery = useQuery({
    queryKey: queryKeys.playerAction(worldId),
    queryFn: ({ signal }) => api.getPlayerAction(worldId, signal),
    enabled: opened && withRail,
  })
  const storedAction = playerActionQuery.data?.text ?? ''
  const playerAction =
    playerActionEdit !== null && playerActionEdit.worldId === worldId
      ? playerActionEdit.text
      : storedAction
  const actionDirty = playerAction !== storedAction
  // Until the GET resolves with draft data the textarea must stay read-only:
  // a failed load is not an empty draft, and saving/continuing from it would
  // overwrite or silently ignore the hidden server text.
  const draftReady = playerActionDraftReady(playerActionQuery)
  const draftError = playerActionQuery.error ?? null

  // An input edit resets the line before the new generation starts: every
  // world query is stale at once.
  const onReplayStarted = () => refreshWorld(queryClient, worldId)

  const resizeSidebar = (event: ReactPointerEvent<HTMLDivElement>) => {
    const element = sidebarRef.current
    if (!element || !window.matchMedia('(min-width: 64rem)').matches) {
      return
    }
    event.preventDefault()
    const startX = event.clientX
    const startWidth = element.getBoundingClientRect().width
    const pageWidth = pageRef.current?.getBoundingClientRect().width ?? startWidth
    let moved = false
    let width = Math.round(startWidth)

    const onMove = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX
      if (!moved && Math.abs(delta) < 4) {
        return
      }
      moved = true
      width = Math.round(clampSidebarWidth(startWidth - delta, pageWidth))
      setDragRightWidth(width)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      setDragRightWidth(null)
      if (moved) {
        update({ directorRailWidth: width })
      }
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  const nudgeSidebar = (delta: number) => {
    const element = sidebarRef.current
    if (!element || !window.matchMedia('(min-width: 64rem)').matches) {
      return
    }
    const pageWidth = pageRef.current?.getBoundingClientRect().width ?? 0
    const width = Math.round(
      clampSidebarWidth(element.getBoundingClientRect().width + delta, pageWidth),
    )
    update({ directorRailWidth: width })
  }

  const railVariables: Record<string, string> = {}
  if (prefs.directorRailWidth !== null) {
    railVariables['--rail-right'] = `${prefs.directorRailWidth}px`
  }
  if (dragRightWidth !== null) {
    railVariables['--rail-right'] = `${dragRightWidth}px`
  }

  const generateMutation = useMutation({
    mutationFn: (trigger: Trigger) => api.generate(worldId, trigger, nextSignal()),
    onSuccess: () => {
      setPlayerActionEdit((prev) => (prev?.worldId === worldId ? null : prev))
      // A trigger may consume the draft or (continue) preserve it on the
      // server. Keep the last known value while refetching; draftReady locks
      // the controls until the authoritative server value arrives.
      queryClient.invalidateQueries({ queryKey: queryKeys.playerAction(worldId) })
      refreshWorld(queryClient, worldId)
    },
  })

  const saveActionMutation = useMutation({
    mutationFn: (text: string) => api.savePlayerAction(worldId, text, nextSignal()),
    onMutate: () => setActionSaveWorld(worldId),
    onSuccess: (saved) => {
      queryClient.setQueryData(queryKeys.playerAction(worldId), saved)
      setPlayerActionEdit((prev) => (prev?.worldId === worldId ? null : prev))
    },
  })

  const pluginsQuery = usePlugins()
  const historyChange = useAfterHistoryChange(worldId)
  const roundRollbackMutation = useMutation({
    mutationFn: (nodeSha: string) => api.rollback(worldId, nodeSha, nextSignal()),
    onSuccess: historyChange,
  })

  const hasThread = messagesQuery.data !== undefined
  const hasRun = runQuery.data !== undefined

  useEffect(() => {
    if (!opened || !hasThread || !hasRun || view !== 'story') {
      return
    }
    const storyPane = storyRoundsRef.current
    const thread = threadRef.current
    if (!storyPane || !thread || !window.matchMedia('(min-width: 64rem)').matches) {
      return
    }

    const storyCards = () =>
      Array.from(storyPane.querySelectorAll<HTMLElement>('.round[data-round]'))
    const threadRounds = () => Array.from(thread.querySelectorAll<HTMLElement>('[data-round]'))

    const syncFromStory = () => {
      const cards = storyCards()
      const rounds = threadRounds()
      if (cards.length === 0 || rounds.length === 0) {
        return
      }
      const paneRect = storyPane.getBoundingClientRect()
      const anchor = paneRect.top + SYNC_MARGIN
      let round = Number(cards[0].dataset.round)
      for (const card of cards) {
        if (card.getBoundingClientRect().top > anchor) {
          break
        }
        round = Number(card.dataset.round)
      }
      const threadRect = thread.getBoundingClientRect()
      const current = rounds.find((block) => Number(block.dataset.round) === round)
      if (current && visibleIn(current.getBoundingClientRect(), threadRect.top, threadRect.bottom)) {
        return
      }
      const target =
        rounds.find((block) => Number(block.dataset.round) >= round) ??
        rounds[rounds.length - 1]
      if (!target) {
        return
      }
      suppressSyncUntil.current = performance.now() + SYNC_SUPPRESS_MS
      thread.scrollTop += target.getBoundingClientRect().top - threadRect.top
    }

    const syncFromThread = () => {
      const cards = storyCards()
      const rounds = threadRounds()
      if (cards.length === 0 || rounds.length === 0) {
        return
      }
      const threadRect = thread.getBoundingClientRect()
      const first =
        rounds.find((block) => block.getBoundingClientRect().bottom > threadRect.top + 4) ??
        rounds[rounds.length - 1]
      const round = Number(first.dataset.round)
      const target = [...cards].reverse().find((card) => Number(card.dataset.round) <= round)
      if (!target) {
        return
      }
      const paneRect = storyPane.getBoundingClientRect()
      if (visibleIn(target.getBoundingClientRect(), paneRect.top, paneRect.bottom)) {
        return
      }
      suppressSyncUntil.current = performance.now() + SYNC_SUPPRESS_MS
      storyPane.scrollTop += target.getBoundingClientRect().top - paneRect.top - SYNC_MARGIN
    }

    const schedule = (source: 'story' | 'thread') => {
      if (performance.now() < suppressSyncUntil.current) {
        return
      }
      if (!window.matchMedia('(min-width: 64rem)').matches) {
        return
      }
      syncSource.current = source
      if (syncFrame.current !== null) {
        return
      }
      syncFrame.current = window.requestAnimationFrame(() => {
        syncFrame.current = null
        const which = syncSource.current
        syncSource.current = null
        if (which === 'story') {
          syncFromStory()
        } else if (which === 'thread') {
          syncFromThread()
        }
      })
    }

    const onStoryScroll = () => schedule('story')
    const onThreadScroll = () => schedule('thread')

    suppressSyncUntil.current = performance.now() + SYNC_SUPPRESS_MS
    syncFromStory()

    storyPane.addEventListener('scroll', onStoryScroll, { passive: true })
    thread.addEventListener('scroll', onThreadScroll, { passive: true })
    return () => {
      storyPane.removeEventListener('scroll', onStoryScroll)
      thread.removeEventListener('scroll', onThreadScroll)
      if (syncFrame.current !== null) {
        window.cancelAnimationFrame(syncFrame.current)
        syncFrame.current = null
        syncSource.current = null
      }
    }
  }, [opened, hasThread, hasRun, worldId, view])

  if (!opened) {
    return openError ? (
      <p className="error" role="alert">
        {openError}
      </p>
    ) : (
      <p className="meta" role="status">
        正在打开世界…
      </p>
    )
  }
  const story = storyQuery.data
  const rounds = story?.rounds ?? []
  const hasRound = rounds.length > 0
  const run = runQuery.data
  const pendingChangeSet = run?.pending_change_set ?? null
  const manualChangesCount = run?.manual_changes_count ?? 0
  const hasManualChanges = manualChangesCount > 0
  const generationBusy = generating || generateMutation.isPending
  const canAct =
    !generationBusy &&
    run !== undefined &&
    !runQuery.error &&
    pendingChangeSet === null &&
    run.interaction_id == null &&
    !hasManualChanges
  const playerSelectionBlocked =
    generating ||
    pendingChangeSet !== null ||
    run?.interaction_id != null ||
    runQuery.isPending ||
    runQuery.error != null
  const trigger: Trigger = storyTrigger(playerAction)
  const creative = mode === 'creative'
  const storyInputEditable = creative
    ? !playerSelectionBlocked && draftReady && !saveActionMutation.isPending
    : canAct && draftReady && !saveActionMutation.isPending
  const storyEditReason =
    historyGate.blockedReason ?? (creative ? '创作模式下剧情输入已改为玩家行动草稿，不能编辑重发' : null)
  const saveFeedbackMatchesWorld = actionSaveWorld === worldId
  const currentTip = story?.world.tip ?? null

  let middle: ReactNode
  if (view === 'history') {
    // The history view reads its own whole-library graph and must not wait on
    // the story payload.
    middle = <WorldHistoryView worldId={worldId} />
  } else if (view === 'state') {
    middle = (
      <WorldStateView
        worldId={worldId}
        playerSelectionBlocked={playerSelectionBlocked}
        stateError={runQuery.error}
        manualChangesCount={manualChangesCount}
      />
    )
  } else if (storyQuery.isPending) {
    middle = (
      <p className="meta" role="status">
        正在加载故事…
      </p>
    )
  } else if (story === undefined) {
    middle = storyQuery.error ? <ErrorAlert error={storyQuery.error} /> : null
  } else {
    middle = (
      <>
        <div className="card-header">
          <h1>{story.world.name}</h1>
          <span className="meta">
            {mode === 'immersive' ? '沉浸模式' : '创作模式'} · {story.world.round_count} 轮
          </span>
        </div>

        <ErrorAlert error={storyQuery.error} prefix="无法刷新故事：" />
        <ErrorAlert error={pluginsQuery.error} prefix="无法加载插件列表：" />

        {roundRollbackMutation.error !== null && (
          <p className="error" role="alert">
            回退失败：{historyErrorMessage(roundRollbackMutation.error)}
          </p>
        )}

        <div className="story-rounds" ref={storyRoundsRef}>
          {rounds.length === 0 ? (
            <p className="meta">
              {creative
                ? '还没有剧情。写下并保存玩家行动草稿，或在导演界面发起导演交互。'
                : '还没有剧情。写下你的行动，或直接继续推进。'}
            </p>
          ) : (
            rounds.map((round) => {
              const narrativeId =
                (round.flow ?? []).find((item) => item.part === 'narrative')?.interaction_id ??
                'none'
              return (
                <StoryRound
                  key={`${story.world.line}:${round.number}:${narrativeId}`}
                  round={round}
                  worldId={worldId}
                  currentTip={currentTip}
                  historyReason={historyGate.blockedReason}
                  storyEditReason={storyEditReason}
                  narrativeEditBlocked={playerSelectionBlocked}
                  rollbackPending={roundRollbackMutation.isPending}
                  onRollback={(nodeSha) => {
                    if (confirmRollback()) {
                      roundRollbackMutation.mutate(nodeSha)
                    }
                  }}
                  onReplayStarted={onReplayStarted}
                  plugins={pluginsQuery.data?.plugins}
                />
              )
            })
          )}
        </div>

        <div className="story-input">
          <label className="visually-hidden" htmlFor="story-action">
            {creative ? '玩家行动（仅保存为草稿，不触发生成）' : '你的行动（留空则继续推进）'}
          </label>
          {draftError !== null ? (
            <div className="story-draft-status">
              <ErrorAlert error={draftError} prefix="无法加载玩家行动草稿：" />
              <button
                type="button"
                className="story-draft-retry"
                onClick={() => void playerActionQuery.refetch()}
                disabled={playerActionQuery.isFetching}
              >
                {playerActionQuery.isFetching ? '重新加载中…' : '重新加载玩家行动草稿'}
              </button>
            </div>
          ) : playerActionQuery.isPending ? (
            <p className="meta story-draft-loading" role="status">
              正在加载玩家行动草稿…
            </p>
          ) : null}
          {!creative && hasManualChanges && (
            <p className="meta" role="status">
              工作区有未提交的手动修改，请先
              <Link to={`/worlds/${worldId}/state`}>前往「世界状态」提交或放弃</Link>
              后再继续推进。
            </p>
          )}
          <div className="story-input-row">
            <textarea
              id="story-action"
              rows={2}
              placeholder={
                draftError !== null
                  ? '玩家行动草稿加载失败，请重新加载后再编辑'
                  : !draftReady
                    ? '正在加载玩家行动草稿…'
                    : creative
                      ? '写下本轮玩家行动，仅作为导演交互时的参考资料；保存不会推进剧情'
                      : '你的行动（留空则继续推进）'
              }
              value={playerAction}
              onChange={(event) => {
                if (saveActionMutation.isError) {
                  saveActionMutation.reset()
                }
                setPlayerActionEdit({ worldId, text: event.target.value })
              }}
              disabled={!storyInputEditable}
            />
            {creative ? (
              <button
                type="button"
                className="story-save"
                onClick={() => {
                  if (!draftReady) {
                    return
                  }
                  saveActionMutation.mutate(playerActionDraftForSave(playerAction))
                }}
                disabled={!storyInputEditable || !actionDirty}
                title="保存本轮玩家行动草稿（不触发生成）"
              >
                {saveActionMutation.isPending ? '保存中…' : '保存玩家行动'}
              </button>
            ) : (
              <button
                type="button"
                className="story-send"
                aria-label={hasRound ? '推进（新的一轮）' : '开始剧情'}
                title={hasRound ? '推进（新的一轮）' : '开始剧情'}
                onClick={() => {
                  if (!draftReady) {
                    return
                  }
                  generateMutation.mutate(trigger)
                }}
                disabled={!canAct || !draftReady || generateMutation.isPending}
              >
                ↑
              </button>
            )}
          </div>
          {creative ? (
            <>
              <ErrorAlert
                error={saveFeedbackMatchesWorld ? saveActionMutation.error : null}
                prefix="保存玩家行动失败："
              />
              {saveFeedbackMatchesWorld && saveActionMutation.isSuccess && !actionDirty ? (
                <p className="meta story-action-saved" role="status">
                  已保存玩家行动草稿（未提交，不会触发生成）
                </p>
              ) : null}
              <p className="meta">
                玩家行动是未提交草稿，不显示为剧情交互；导演交互时随当前输入发送，随下一次正文提交。
              </p>
            </>
          ) : (
            <ErrorAlert error={generateMutation.error} />
          )}
        </div>
      </>
    )
  }

  return (
    <section
      className={withRail ? 'story-page' : 'story-page story-page-solo'}
      style={railVariables as CSSProperties}
      ref={pageRef}
    >
      <div className="story-main">{middle}</div>

      {withRail && (
        <>
          <div
            className="story-resizer"
            role="separator"
            aria-orientation="vertical"
            aria-label="调整导演栏宽度"
            tabIndex={0}
            onPointerDown={resizeSidebar}
            onKeyDown={(event) => {
              if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') {
                return
              }
              event.preventDefault()
              nudgeSidebar(event.key === 'ArrowLeft' ? 16 : -16)
            }}
          />

          <aside
            className={mode === 'immersive' ? 'story-sidebar immersive' : 'story-sidebar'}
            id="director-sidebar"
            aria-label="导演界面"
            ref={sidebarRef}
          >
            <DirectorPanel
              worldId={worldId}
              run={run}
              statusError={runQuery.error}
              messages={messagesQuery.data?.events}
              messagesError={messagesQuery.error}
              threadRef={threadRef}
              prefs={prefs}
              historyReason={historyGate.blockedReason}
              currentTip={currentTip}
              onPrefsChange={update}
              onChanged={() => refreshWorld(queryClient, worldId)}
              onReplayStarted={onReplayStarted}
            />
          </aside>
        </>
      )}
    </section>
  )
}
