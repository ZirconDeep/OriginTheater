import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { api, queryKeys, refreshWorld, type RunState } from '../api/client'
import { pollChanged, type WorldPollSample } from '../lib/worldPoll'

const BUSY_POLL_MS = 200
const IDLE_POLL_MS = 4000

/**
 * The live run state for a world.
 *
 * Several components observe the same query, but only the observer that
 * passes `poll` arms the timer: the page's single polling observer.
 */
export function useRun(worldId: string, enabled: boolean, poll = false) {
  return useQuery<RunState>({
    queryKey: queryKeys.run(worldId),
    queryFn: ({ signal }) => api.run(worldId, signal),
    enabled,
    refetchInterval: poll
      ? (query) => (query.state.data?.busy ? BUSY_POLL_MS : IDLE_POLL_MS)
      : false,
  })
}

/**
 * The one polling observer, mounted once for the open world.
 *
 * The run response carries both the world revision and the idle manual-change
 * signature. When either changes, every query under the world's key is
 * refreshed; the first value seen is only remembered, never acted on. The
 * server withholds the signature while generating or while an interaction is
 * open, so a withheld signature is neither compared nor remembered over the
 * last idle one.
 */
export function useWorldPoll(worldId: string | null, enabled: boolean): void {
  const queryClient = useQueryClient()
  const query = useRun(worldId ?? '', enabled && worldId !== null, true)
  const previous = useRef<{ worldId: string | null; sample: WorldPollSample } | null>(null)

  useEffect(() => {
    const run = query.data
    if (run === undefined) {
      return
    }
    const next: WorldPollSample = {
      rev: run.rev,
      manualSig: run.busy || run.interaction_id != null ? null : run.manual_changes_sig,
    }
    const last = previous.current?.worldId === worldId ? previous.current.sample : null
    if (pollChanged(last, next)) {
      refreshWorld(queryClient, worldId ?? '')
    }
    previous.current = {
      worldId,
      sample: { rev: next.rev, manualSig: next.manualSig ?? last?.manualSig ?? null },
    }
  }, [query.data, queryClient, worldId])
}
