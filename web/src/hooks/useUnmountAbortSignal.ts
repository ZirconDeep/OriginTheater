import { useEffect, useRef } from 'react'

/**
 * Returns a signal factory for user-initiated requests: each call creates a
 * fresh controller and the latest one is aborted when the component unmounts.
 */
export function useUnmountAbortSignal(): () => AbortSignal {
  const controllerRef = useRef<AbortController | null>(null)

  useEffect(() => {
    return () => {
      controllerRef.current?.abort()
    }
  }, [])

  return () => {
    controllerRef.current = new AbortController()
    return controllerRef.current.signal
  }
}
