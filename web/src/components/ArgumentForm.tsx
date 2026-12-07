import { useState, type FormEvent } from 'react'

import {
  argumentFields,
  draftPayload,
  initialDraft,
  type ArgumentField,
  type ArgumentSchema,
} from '../lib/plugins'

export type ArgumentFormProps = {
  /** The JSON schema the plugin declared for this button's arguments. */
  schema: ArgumentSchema
  onCancel: () => void
  /** Called with only the keys the author filled in; never while a required one is empty. */
  onSubmit: (values: Record<string, unknown>) => void
}

/**
 * A form derived from a button's argument schema, in the schema's order. The
 * draft starts from the declared defaults, and the payload carries only the
 * declared keys whose value left that default.
 */
export function ArgumentForm({ schema, onCancel, onSubmit }: ArgumentFormProps) {
  const [draft, setDraft] = useState<Record<string, unknown>>(() => initialDraft(schema))
  const [missing, setMissing] = useState<string[]>([])
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const { arguments: values, missing: missingKeys } = draftPayload(schema, draft)
    setMissing(missingKeys)
    if (missingKeys.length === 0) {
      onSubmit(values)
    }
  }
  const fields = argumentFields(schema)
  return (
    <form className="argument-form" onSubmit={submit}>
      {fields.map((field) => (
        <ArgumentInput
          key={field.key}
          field={field}
          value={draft[field.key]}
          onChange={(value) => setDraft({ ...draft, [field.key]: value })}
          invalid={missing.includes(field.key)}
        />
      ))}
      <div className="argument-form-actions">
        <button type="submit" className="history-action">
          确定
        </button>
        <button type="button" className="history-action" onClick={onCancel}>
          取消
        </button>
      </div>
      {missing.length > 0 && (
        <p className="error" role="alert">
          请填写必填项：{missing.map((key) => fields.find((f) => f.key === key)?.label ?? key).join('、')}
        </p>
      )}
    </form>
  )
}

type InputProps = {
  field: ArgumentField
  value: unknown
  onChange: (value: unknown) => void
  invalid: boolean
}

function ArgumentInput({ field, value, onChange, invalid }: InputProps) {
  const label = field.label + (field.required ? ' *' : '')
  const title = field.description || undefined
  if (field.kind === 'switch') {
    return (
      <label title={title}>
        <input type="checkbox" checked={value === true} onChange={(event) => onChange(event.target.checked)} />
        {label}
      </label>
    )
  }
  if (field.kind === 'select') {
    return (
      <label title={title}>
        {label}
        <select value={typeof value === 'string' ? value : ''} onChange={(event) => onChange(event.target.value)}>
          {/* Always an empty option: a required choice with no default must show
              that nothing is chosen, not the first entry. */}
          <option value="">{field.required ? '请选择…' : '（不指定）'}</option>
          {field.options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>
    )
  }
  if (field.kind === 'number') {
    return (
      <label title={title}>
        {label}
        <input
          type="number"
          step={field.integer ? 1 : 'any'}
          value={typeof value === 'number' ? value : ''}
          aria-invalid={invalid || undefined}
          onChange={(event) => onChange(event.target.value === '' ? '' : Number(event.target.value))}
        />
      </label>
    )
  }
  return (
    <label title={title}>
      {label}
      <input
        type="text"
        value={typeof value === 'string' ? value : ''}
        aria-invalid={invalid || undefined}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  )
}
