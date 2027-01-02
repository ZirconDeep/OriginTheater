import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { api, historyErrorMessage, queryKeys, refreshWorld, type Trigger } from '../api/client'
import { DirectorPanel } from '../components/DirectorPanel'
import { ErrorAlert } from '../components/ErrorAlert'
import { CloseIcon, PanelRightIcon, SendIcon } from '../components/icons'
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
import { useTheme } from '../themes/useTheme'

const MIN_SIDEBAR_WIDTH = 220
const MIN_STORY_WIDTH = 280
const DIVIDER_WIDTH = 20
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
  const location = useLocation()
  const nextSignal = useUnmountAbortSignal()
  const { activeTheme } = useTheme()
  const storyLayout = activeTheme.layout.story
  const isSplitHorizontal = storyLayout === 'split-right' || storyLayout === 'split-left'
  const isDrawerLayout = storyLayout === 'drawer-right'

  const { prefs, update } = useDisplayPrefs(worldId)
  const [playerActionEdit, setPlayerActionEdit] = useState<{ worldId: string; text: string } | null>(null)
  const [actionSaveWorld, setActionSaveWorld] = useState<string | null>(null)
  const [dragRightWidth, setDragRightWidth] = useState<number | null>(null)
  const withRail = view === 'story'
  const drawerScope = withRail && isDrawerLayout ? `${location.key}:${worldId}:${storyLayout}` : null
  const [drawerState, setDrawerState] = useState<{ open: boolean; scope: string | null }>({
    open: false,
    scope: drawerScope,
  })
  if (drawerState.scope !== drawerScope) {
    setDrawerState({ open: false, scope: drawerScope })
  }
  const isDrawerOpen = drawerState.open && drawerState.scope === drawerScope
  const pageRef = useRef<HTMLElement>(null)
  const storyRoundsRef = useRef<HTMLDivElement>(null)
  const sidebarRef = useRef<HTMLElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const drawerToggleRef = useRef<HTMLButtonElement>(null)
  const drawerCloseRef = useRef<HTMLButtonElement>(null)
  const wasDrawerOpen = useRef(false)
  const disposeDragRef = useRef<(() => void) | null>(null)
  const suppressSyncUntil = useRef(0)
  const syncFrame = useRef<number | null>(null)
  const syncSource = useRef<'story' | 'thread' | null>(null)

  useEffect(() => () => disposeDragRef.current?.(), [])

  // Escape closes the drawer unless an inner form (edit/branch) handled Escape.
  useEffect(() => {
    if (!isDrawerOpen) {
      return
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) {
        setDrawerState({ open: false, scope: drawerScope })
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [isDrawerOpen, drawerScope])

  // Manage keyboard focus when the drawer opens or closes.
  useEffect(() => {
    if (isDrawerOpen) {
      drawerCloseRef.current?.focus()
    } else if (wasDrawerOpen.current && withRail && isDrawerLayout) {
      drawerToggleRef.current?.focus()
    }
    wasDrawerOpen.current = isDrawerOpen
  }, [isDrawerOpen, withRail, isDrawerLayout])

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
  const draftReady = playerActionDraftReady(playerActionQuery)
  const draftError = playerActionQuery.error ?? null

  const onReplayStarted = () => refreshWorld(queryClient, worldId)

  const resizeSidebar = (event: ReactPointerEvent<HTMLDivElement>) => {
    const element = sidebarRef.current
    if (!element || !isSplitHorizontal || !window.matchMedia('(min-width: 64rem)').matches) {
      return
    }
    disposeDragRef.current?.()
    event.preventDefault()
    const startX = event.clientX
    const startWidth = element.getBoundingClientRect().width
    const pageWidth = pageRef.current?.getBoundingClientRect().width ?? startWidth
    const direction = storyLayout === 'split-left' ? 1 : -1
    let moved = false
    let width = Math.round(startWidth)

    const onMove = (moveEvent: PointerEvent) => {
      const delta = moveEvent.clientX - startX
      if (!moved && Math.abs(delta) < 4) {
        return
      }
      moved = true
      width = Math.round(clampSidebarWidth(startWidth + delta * direction, pageWidth))
      setDragRightWidth(width)
    }
    const onUp = () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      window.removeEventListener('pointercancel', onUp)
      disposeDragRef.current = null
      setDragRightWidth(null)
      if (moved) {
        update({ directorRailWidth: width })
      }
    }
    disposeDragRef.current = onUp
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    window.addEventListener('pointercancel', onUp)
  }

  const nudgeSidebar = (delta: number) => {
    const element = sidebarRef.current
    if (!element || !isSplitHorizontal || !window.matchMedia('(min-width: 64rem)').matches) {
      return
    }
    const pageWidth = pageRef.current?.getBoundingClientRect().width ?? 0
    const width = Math.round(
      clampSidebarWidth(element.getBoundingClientRect().width + delta, pageWidth),
    )
    update({ directorRailWidth: width })
  }

  const railVariables: Record<string, string> = {}
  if (isSplitHorizontal && prefs.directorRailWidth !== null) {
    railVariables['--rail-right'] = `${prefs.directorRailWidth}px`
  }
  if (isSplitHorizontal && dragRightWidth !== null) {
    railVariables['--rail-right'] = `${dragRightWidth}px`
  }

  const generateMutation = useMutation({
    mutationFn: (trigger: Trigger) => api.generate(worldId, trigger, nextSignal()),
    onSuccess: () => {
      setPlayerActionEdit((prev) => (prev?.worldId === worldId ? null : prev))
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

  const hasStory = storyQuery.data !== undefined
  const hasThread = messagesQuery.data !== undefined
  const hasRun = runQuery.data !== undefined

  useEffect(() => {
    if (!opened || !hasStory || !hasThread || !hasRun || view !== 'story' || isDrawerLayout) {
      return
    }
    const storyPane = storyRoundsRef.current
    const thread = threadRef.current
    if (!storyPane || !thread) {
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

    if (window.matchMedia('(min-width: 64rem)').matches) {
      suppressSyncUntil.current = performance.now() + SYNC_SUPPRESS_MS
      syncFromStory()
    }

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
  }, [opened, hasStory, hasThread, hasRun, worldId, view, isDrawerLayout])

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
  const hasOpenInteraction = run?.interaction_id != null
  const isInterrupted = hasOpenInteraction && !generating && pendingChangeSet === null
  const directorAttention = pendingChangeSet !== null || generating || isInterrupted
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
    historyGate.blockedReason ?? (creative ? '创作模式下剧情输入为玩家行动草稿' : null)
  const saveFeedbackMatchesWorld = actionSaveWorld === worldId
  const currentTip = story?.world.tip ?? null

  let middle: ReactNode
  if (view === 'history') {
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
        <div className="card-header" data-slot="story-header">
          <div className="story-header-title">
            <h1>{story.world.name}</h1>
            <span className="badge">{mode === 'immersive' ? '沉浸' : '创作'}</span>
            <span className="meta">{story.world.round_count} 轮</span>
          </div>
          {isDrawerLayout && (
            <button
              ref={drawerToggleRef}
              type="button"
              className={`director-drawer-toggle${directorAttention ? ' has-attention' : ''}`}
              aria-expanded={isDrawerOpen}
              aria-controls="director-sidebar"
              onClick={() =>
                setDrawerState((current) => ({
                  open: !(current.open && current.scope === drawerScope),
                  scope: drawerScope,
                }))
              }
            >
              <PanelRightIcon />
              <span>导演</span>
              {pendingChangeSet !== null && <span className="badge badge-warning">待批准</span>}
              {pendingChangeSet === null && generating && (
                <span className="badge badge-accent">生成中</span>
              )}
              {isInterrupted && <span className="badge badge-warning">待收尾</span>}
            </button>
          )}
        </div>

        <ErrorAlert error={storyQuery.error} prefix="无法刷新故事：" />
        <ErrorAlert error={pluginsQuery.error} prefix="无法加载插件列表：" />

        {roundRollbackMutation.error !== null && (
          <p className="error" role="alert">
            回退失败：{historyErrorMessage(roundRollbackMutation.error)}
          </p>
        )}

        <div className="story-rounds" data-slot="story-feed" ref={storyRoundsRef}>
          {rounds.length === 0 ? (
            <div className="empty-state">
              <p className="meta">还没有剧情</p>
            </div>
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

        <div className="story-input" data-slot="story-composer">
          <label className="visually-hidden" htmlFor="story-action">
            {creative ? '玩家行动草稿' : '你的行动'}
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
                {playerActionQuery.isFetching ? '重新加载中…' : '重试'}
              </button>
            </div>
          ) : playerActionQuery.isPending ? (
            <p className="meta story-draft-loading" role="status">
              正在加载草稿…
            </p>
          ) : null}
          {!creative && hasManualChanges && (
            <p className="meta" role="status">
              工作区有未提交修改，请先
              <Link to={`/worlds/${worldId}/state`}>前往「世界状态」处理</Link>。
            </p>
          )}
          <div className="story-input-row">
            <textarea
              id="story-action"
              rows={2}
              placeholder={
                draftError !== null
                  ? '草稿加载失败'
                  : !draftReady
                    ? '加载中…'
                    : creative
                      ? '本轮玩家行动草稿…'
                      : '你的行动（留空继续推进）…'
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
                className="story-save btn-primary"
                onClick={() => {
                  if (!draftReady) {
                    return
                  }
                  saveActionMutation.mutate(playerActionDraftForSave(playerAction))
                }}
                disabled={!storyInputEditable || !actionDirty}
                title="保存本轮玩家行动草稿"
              >
                {saveActionMutation.isPending ? '保存中…' : '保存行动'}
              </button>
            ) : (
              <button
                type="button"
                className="story-send btn-primary"
                aria-label={hasRound ? '推进剧情' : '开始剧情'}
                title={hasRound ? '推进剧情' : '开始剧情'}
                onClick={() => {
                  if (!draftReady) {
                    return
                  }
                  generateMutation.mutate(trigger)
                }}
                disabled={!canAct || !draftReady || generateMutation.isPending}
              >
                <SendIcon />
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
                  已保存
                </p>
              ) : null}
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
      data-slot="story-workspace"
      data-story-layout={withRail ? storyLayout : 'solo'}
      data-mode={mode}
      style={railVariables as CSSProperties}
      ref={pageRef}
    >
      <div className="story-main" data-slot="story-main" inert={isDrawerOpen || undefined}>
        {middle}
      </div>

      {withRail && (
        <>
          {isSplitHorizontal && (
            <div
              className="story-resizer"
              data-slot="story-resizer"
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
                const sign = storyLayout === 'split-left' ? 1 : -1
                nudgeSidebar((event.key === 'ArrowRight' ? 16 : -16) * sign)
              }}
            />
          )}

          {isDrawerOpen && (
            <div
              className="director-drawer-backdrop"
              aria-hidden="true"
              onClick={() => setDrawerState({ open: false, scope: drawerScope })}
            />
          )}

          <aside
            className={mode === 'immersive' ? 'story-sidebar immersive' : 'story-sidebar'}
            data-slot="director-rail"
            data-drawer={isDrawerLayout ? 'true' : undefined}
            data-drawer-open={isDrawerLayout ? String(isDrawerOpen) : undefined}
            role={isDrawerLayout && isDrawerOpen ? 'dialog' : undefined}
            aria-modal={isDrawerLayout && isDrawerOpen ? true : undefined}
            aria-hidden={isDrawerLayout && !isDrawerOpen ? true : undefined}
            inert={isDrawerLayout && !isDrawerOpen ? true : undefined}
            id="director-sidebar"
            aria-label="导演界面"
            ref={sidebarRef}
          >
            {isDrawerLayout && (
              <div className="director-drawer-bar">
                <span className="director-drawer-title">导演界面</span>
                <button
                  ref={drawerCloseRef}
                  type="button"
                  className="icon-button"
                  aria-label="关闭导演抽屉"
                  onClick={() => setDrawerState({ open: false, scope: drawerScope })}
                >
                  <CloseIcon />
                </button>
              </div>
            )}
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
