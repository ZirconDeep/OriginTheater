import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'

import { api, historyErrorMessage } from '../api/client'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { confirmEditInput } from '../hooks/useHistoryChange'
import { CheckIcon, CloseIcon, EditIcon } from './icons'

type Props = {
  worldId: string
  nodeSha: string
  /** The stored user event; its channel decides story vs director replay. */
  channel: string
  kind: string
  text: string | null
  /** The shared history gate reason, or null when editing is allowed. */
  reason: string | null
  /** Called after the server has reset the line and started the replay. */
  onReplayStarted: () => void
}

/**
 * Inline rewrite affordance for one user event. Submitting resets the current
 * line to the event's node parent and immediately sends the edited version; the
 * reset is destructive, so it is confirmed just before the request. The server
 * derives the channel from the stored event, so a director message can never
 * accidentally restart as a story action.
 */
export function InputEditor({
  worldId,
  nodeSha,
  channel,
  kind,
  text: original,
  reason,
  onReplayStarted,
}: Props) {
  const nextSignal = useUnmountAbortSignal()
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState(original ?? '')
  const [validation, setValidation] = useState<string | null>(null)

  const mutation = useMutation({
    mutationFn: (next: string) => api.editInput(worldId, nodeSha, next, nextSignal()),
    onSuccess: () => {
      setEditing(false)
      setValidation(null)
      onReplayStarted()
    },
  })

  const isDirector = channel === 'director'
  const busy = mutation.isPending

  const cancel = () => {
    if (busy) {
      return
    }
    setEditing(false)
    setValidation(null)
    mutation.reset()
  }

  const submit = () => {
    const trimmed = text.trim()
    if (isDirector && !trimmed) {
      setValidation('消息不能为空')
      return
    }
    if (!confirmEditInput()) {
      return
    }
    setValidation(null)
    mutation.mutate(trimmed)
  }

  const error = validation ?? (mutation.error ? historyErrorMessage(mutation.error) : null)
  const label = isDirector
    ? '编辑导演消息'
    : kind === 'continue'
      ? '编辑这次推进'
      : '编辑剧情输入'

  if (!editing) {
    return (
      <button
        type="button"
        className="history-action icon-button input-edit-trigger"
        aria-label="编辑并重发"
        disabled={reason !== null}
        title={reason ?? '编辑这次输入，并从输入之前重发'}
        onClick={() => {
          setText(original ?? '')
          setValidation(null)
          mutation.reset()
          setEditing(true)
        }}
      >
        <EditIcon />
      </button>
    )
  }

  return (
    <div className="input-editor-inline">
      <div className="input-edit-form">
        <textarea
          rows={2}
          value={text}
          aria-label={label}
          placeholder={
            isDirector ? '编辑你发给导演的消息' : '留空则按「继续推进」重发'
          }
          autoFocus
          disabled={busy}
          onChange={(event) => {
            setText(event.target.value)
            setValidation(null)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.preventDefault()
              event.stopPropagation()
              cancel()
            } else if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
              event.preventDefault()
              submit()
            }
          }}
        />
        <button
          type="button"
          className="history-action icon-button"
          aria-label="确认编辑并重发"
          title="确认编辑并重发"
          disabled={busy || reason !== null}
          onClick={submit}
        >
          <CheckIcon />
        </button>
        <button
          type="button"
          className="history-action icon-button"
          aria-label="取消编辑"
          title="取消编辑"
          disabled={busy}
          onClick={cancel}
        >
          <CloseIcon />
        </button>
      </div>
      {error !== null && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </div>
  )
}
