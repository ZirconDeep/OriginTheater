import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'

import { api, queryKeys, refreshWorld, type RunState } from '../api/client'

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
 * The run response also carries the world revision. When that revision
 * changes, every query under the world's key is refreshed; the first
 * revision seen is only remembered, never acted on.
 */
export function useWorldPoll(worldId: string | null, enabled: boolean): void {
  const queryClient = useQueryClient()
  const query = useRun(worldId ?? '', enabled && worldId !== null, true)
  const previous = useRef<{ worldId: string | null; rev: string } | null>(null)

  useEffect(() => {
    const rev = query.data?.rev
    if (rev === undefined) {
      return
    }
    const last = previous.current
    if (last === null || last.worldId !== worldId) {
      previous.current = { worldId, rev }
      return
    }
    if (last.rev !== rev) {
      previous.current = { worldId, rev }
      refreshWorld(queryClient, worldId ?? '')
    }
  }, [query.data?.rev, queryClient, worldId])
}
