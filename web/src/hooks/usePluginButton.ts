import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'

import { api, refreshWorld, type PluginActionResponse } from '../api/client.ts'
import {
  isCancelledAction,
  isNotRunning,
  isRemoteRunning,
  pluginErrorMessage,
  reduceButton,
  type ButtonEvent,
  type ButtonState,
} from '../lib/plugins.ts'
import { enqueuePluginAction, type PluginActionTarget } from './pluginAction.ts'

/** A run this page waits for. `dispatched`: its request has left the queue, so only the server can stop it now. */
type Run = { token: number; controller: AbortController; dispatched: boolean }

/**
 * One plugin button: its state machine, the run it queues and the cancel.
 * Events carry their run's token, so a late answer from an earlier run never
 * touches the one being waited for.
 */
export function usePluginButton(
  pluginId: string,
  action: string,
  target: PluginActionTarget,
  onResult?: (result: PluginActionResponse | null) => void,
) {
  const queryClient = useQueryClient()
  const [state, setState] = useState<ButtonState>({ phase: 'idle' })
  /** The latest run; each click makes a new one. */
  const run = useRef<Run | null>(null)
  const onResultRef = useRef(onResult)
  useEffect(() => {
    onResultRef.current = onResult
  }, [onResult])
  const dispatch = (event: ButtonEvent) => setState((old) => reduceButton(old, event))
  /** New media and the refreshed round arrive with the world queries. */
  const refreshWorldQueries = () => {
    if (target.world_id !== undefined) {
      refreshWorld(queryClient, target.world_id)
    }
  }

  // Leaving the page drops the request this button waits for; the server runs on.
  useEffect(() => () => run.current?.controller.abort(), [])

  const start = (values: Record<string, unknown>) => {
    const token = (run.current?.token ?? 0) + 1
    const mine: Run = { token, controller: new AbortController(), dispatched: false }
    run.current = mine
    dispatch({ type: 'queued', token })
    enqueuePluginAction(
      pluginId,
      action,
      { ...target, arguments: values },
      mine.controller.signal,
      () => {
        mine.dispatched = true
        dispatch({ type: 'start', token })
      },
    ).then(
      (result) => {
        if (run.current?.token !== token || mine.controller.signal.aborted) {
          return
        }
        dispatch({ type: 'succeeded', text: result.text ?? null, token })
        onResultRef.current?.(result)
        refreshWorldQueries()
      },
      (error: unknown) => {
        if (run.current?.token !== token || mine.controller.signal.aborted) {
          return
        }
        if (isCancelledAction(error)) {
          dispatch({ type: 'cancelled', token })
        } else if (isRemoteRunning(error)) {
          dispatch({ type: 'remote', token })
        } else {
          onResultRef.current?.(null)
          dispatch({ type: 'failed', message: pluginErrorMessage(error), token })
        }
      },
    )
  }

  const cancel = () => {
    const mine = run.current
    if (mine !== null && !mine.dispatched) {
      // Still waiting for a slot: nothing was sent, so there is nothing to ask the server to stop.
      mine.controller.abort()
      dispatch({ type: 'cancelled', token: mine.token })
      return
    }
    // Never through the queue: it would wait behind the very request it stops.
    // The request itself is not aborted either: it ends as the server says it did.
    const token = mine?.token
    api.cancelPluginAction(pluginId, action, target).then(
      () => dispatch({ type: 'cancelRequested', token }),
      (error: unknown) => {
        if (isNotRunning(error)) {
          // It had ended by itself; whatever it made is in the story by now.
          dispatch({ type: 'notRunning', token })
          refreshWorldQueries()
        } else {
          // Refused: the run goes on, and the button keeps saying so.
          dispatch({ type: 'cancelFailed', message: pluginErrorMessage(error), token })
        }
      },
    )
  }

  return { state, start, cancel, reset: () => dispatch({ type: 'reset' }) }
}
