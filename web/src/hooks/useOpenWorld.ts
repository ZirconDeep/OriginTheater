import { useEffect, useState } from 'react'

import { api, errorMessage } from '../api/client'

/**
 * Opens a world once and reports failures; queries gate on `opened`.
 *
 * The result only applies to the world it was opened for, so switching
 * worlds never leaves a previous world reported as open.
 */
export function useOpenWorld(worldId: string | null): {
  opened: boolean
  error: string | null
} {
  const [state, setState] = useState<{
    id: string
    opened: boolean
    error: string | null
  } | null>(null)

  useEffect(() => {
    if (worldId === null) {
      return
    }
    const controller = new AbortController()
    api
      .openWorld(worldId, controller.signal)
      .then(() => setState({ id: worldId, opened: true, error: null }))
      .catch((openError: unknown) => {
        if (openError instanceof DOMException && openError.name === 'AbortError') {
          return
        }
        setState({ id: worldId, opened: false, error: errorMessage(openError) })
      })
    return () => {
      controller.abort()
      setState(null)
    }
  }, [worldId])

  if (worldId === null || state === null || state.id !== worldId) {
    return { opened: false, error: null }
  }
  return { opened: state.opened, error: state.error }
}
