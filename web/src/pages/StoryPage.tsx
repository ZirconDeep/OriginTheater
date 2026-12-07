import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'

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
  const [playerAction, setPlayerAction] = useState('')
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

  const generating = runQuery.data?.busy ?? false

  const messagesQuery = useQuery({
    queryKey: queryKeys.directorEvents(worldId),
    queryFn: ({ signal }) => api.directorEvents(worldId, signal),
    enabled: opened && withRail,
  })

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
      setPlayerAction('')
      refreshWorld(queryClient, worldId)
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
  const mode = run?.mode ?? story?.mode ?? 'creative'
  const pendingChangeSet = run?.pending_change_set ?? null
  const generationBusy = generating || generateMutation.isPending
  const canAct =
    !generationBusy &&
    run !== undefined &&
    !runQuery.error &&
    pendingChangeSet === null &&
    run.interaction_id == null
  const playerSelectionBlocked =
    generating ||
    pendingChangeSet !== null ||
    run?.interaction_id != null ||
    runQuery.isPending ||
    runQuery.error != null
  const trimmed = playerAction.trim()
  const trigger: Trigger = trimmed
    ? { type: 'player_action', text: trimmed }
    : { type: 'continue' }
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
            <p className="meta">还没有剧情。写下你的行动，或直接继续推进。</p>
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
            你的行动（留空则继续推进）
          </label>
          <div className="story-input-row">
            <textarea
              id="story-action"
              rows={2}
              placeholder="你的行动（留空则继续推进）"
              value={playerAction}
              onChange={(event) => setPlayerAction(event.target.value)}
              disabled={!canAct}
            />
            <button
              type="button"
              className="story-send"
              aria-label={hasRound ? '推进（新的一轮）' : '开始剧情'}
              title={hasRound ? '推进（新的一轮）' : '开始剧情'}
              onClick={() => generateMutation.mutate(trigger)}
              disabled={!canAct || generateMutation.isPending}
            >
              ↑
            </button>
          </div>
          <ErrorAlert error={generateMutation.error} />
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
