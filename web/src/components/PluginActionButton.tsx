import { useState, type ReactNode } from 'react'

import type { PluginActionResponse, PluginButton } from '../api/client'
import { usePluginButton } from '../hooks/usePluginButton'
import type { PluginActionTarget } from '../hooks/pluginAction'
import { hasArguments, type ArgumentSchema, type ButtonState } from '../lib/plugins'
import { ArgumentForm } from './ArgumentForm'

export type PluginButtonDisplayProps = {
  label: string
  state: ButtonState
  /** `history-action` on a story round, `settings-mini` on the settings page. */
  buttonClass: string
  /** Off while the plugin itself cannot run, whatever the button's own state. */
  disabled?: boolean
  /** Whether the argument form is open; a button without one leaves it unsaid. */
  expanded?: boolean
  /** The argument form, while it is open. */
  form?: ReactNode
  onMain: () => void
  onCancel: () => void
}

/**
 * How a plugin button reads in each of its states; it holds no state of its own.
 * While a run waits in the queue or is going, the button cannot be clicked again
 * and a cancel sits beside it.
 */
export function PluginButtonDisplay({
  label,
  state,
  buttonClass,
  disabled = false,
  expanded,
  form,
  onMain,
  onCancel,
}: PluginButtonDisplayProps) {
  const waiting = state.phase === 'queued' || state.phase === 'running'
  return (
    <div className="round-plugin">
      <button
        type="button"
        className={buttonClass}
        disabled={disabled || waiting}
        aria-busy={waiting}
        aria-expanded={expanded}
        onClick={onMain}
      >
        {state.phase === 'queued' ? '排队中…' : state.phase === 'running' ? `${label}…` : label}
      </button>
      {waiting && (
        <button
          type="button"
          className={buttonClass}
          aria-label={`取消${label}`}
          onClick={onCancel}
        >
          取消
        </button>
      )}
      {state.phase === 'running' && state.remote === true && (
        <p className="meta" role="status">
          正在运行（可能是刷新前或别的标签页启动的）
        </p>
      )}
      {state.phase === 'running' && state.cancelError !== undefined && (
        <p className="error" role="alert">
          {`取消失败：${state.cancelError}`}
        </p>
      )}
      {form}
      {(state.phase === 'done' || state.phase === 'cancelled') &&
        state.text !== null &&
        state.text !== '' && (
          <p className="meta" role="status">
            {state.text}
          </p>
        )}
      {state.phase === 'failed' && (
        <p className="error" role="alert">
          {state.message}
        </p>
      )}
    </div>
  )
}

type ActionProps = {
  pluginId: string
  button: PluginButton
  /** The world and round the action belongs to; a settings-page button names neither. */
  target: PluginActionTarget
  buttonClass: string
  /** Off while the plugin itself cannot run. */
  disabled?: boolean
  onResult?: (result: PluginActionResponse | null) => void
}

/**
 * One button a plugin declares, on a story round or on its settings page: its
 * argument form, its run, and how it reads while they last.
 */
export function PluginActionButton({
  pluginId,
  button,
  target,
  buttonClass,
  disabled,
  onResult,
}: ActionProps) {
  const { state, start, cancel, reset } = usePluginButton(pluginId, button.action, target, onResult)
  const [formOpen, setFormOpen] = useState(false)
  const parameters: ArgumentSchema = button.parameters ?? {}
  const hasForm = hasArguments(parameters)

  return (
    <PluginButtonDisplay
      label={button.label}
      state={state}
      buttonClass={buttonClass}
      disabled={disabled}
      expanded={hasForm ? formOpen : undefined}
      onMain={() => {
        if (state.phase !== 'idle') {
          reset()
        }
        if (hasForm) {
          setFormOpen(!formOpen)
        } else {
          start({})
        }
      }}
      onCancel={cancel}
      form={
        formOpen && (
          <ArgumentForm
            schema={parameters}
            onCancel={() => setFormOpen(false)}
            onSubmit={(values) => {
              setFormOpen(false)
              start(values)
            }}
          />
        )
      }
    />
  )
}
