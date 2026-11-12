import { errorMessage } from '../api/client'

export function ErrorAlert({ error, prefix }: { error: unknown; prefix?: string }) {
  if (error === null || error === undefined) {
    return null
  }
  return (
    <p className="error" role="alert">
      {prefix}
      {errorMessage(error)}
    </p>
  )
}
