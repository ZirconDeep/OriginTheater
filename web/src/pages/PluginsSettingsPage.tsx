import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'

import {
  ApiError,
  api,
  normalizePlugin,
  queryKeys,
  type PluginActionResponse,
  type PluginField,
  type PluginListItem,
  type PluginUpdate,
  type ValidationField,
} from '../api/client'
import { PluginActionButton } from '../components/PluginActionButton'
import { ErrorAlert } from '../components/ErrorAlert'
import { useUnmountAbortSignal } from '../hooks/useUnmountAbortSignal'
import { usePlugins } from '../hooks/usePlugins'
import { isSecretField, pluginErrorMessage, settingsUpdate } from '../lib/plugins'
import { hasSettingsComponent, settingsComponents, type PluginSettingsProps } from '../plugins/registry'

/**
 * The plugins page: every built-in plugin with its switch and runtime state,
 * and the selected plugin's settings as a form the host renders from the
 * plugin's declaration. A plugin may bring a component of its own, rendered
 * under the form; when this build lacks it the page says so.
 */
export function PluginsSettingsPage() {
  const queryClient = useQueryClient()
  const nextSignal = useUnmountAbortSignal()
  const [chosen, setChosen] = useState<string | null>(null)
  // Bumped per plugin after each saved settings form, so only that plugin's
  // form restarts from what was saved without discarding other plugins' drafts.
  const [formResetCounters, setFormResetCounters] = useState<Record<string, number>>({})
  const [saveErrors, setSaveErrors] = useState<Record<string, unknown>>({})
  const [actionData, setActionData] = useState<
    Record<string, Record<string, Record<string, unknown> | null | undefined>>
  >({})
  const pluginsQuery = usePlugins()
  const plugins = pluginsQuery.data?.plugins ?? []
  const current = plugins.find((plugin) => plugin.id === chosen) ?? plugins[0]

  const updatePluginCache = (item: Parameters<typeof normalizePlugin>[0]) => {
    const saved = normalizePlugin(item)
    queryClient.setQueryData(queryKeys.plugins, (old: { plugins: PluginListItem[] } | undefined) =>
      old ? { plugins: old.plugins.map((plugin) => (plugin.id === saved.id ? saved : plugin)) } : old,
    )
    return saved
  }

  const save = useMutation({
    mutationFn: ({ id, payload }: { id: string; payload: PluginUpdate }) =>
      api.savePlugin(id, payload, nextSignal()),
    onMutate: ({ id }) => {
      setSaveErrors((prev) => {
        if (!(id in prev)) {
          return prev
        }
        const next = { ...prev }
        delete next[id]
        return next
      })
    },
    onSuccess: (item, { id, payload }) => {
      updatePluginCache(item)
      setSaveErrors((prev) => {
        if (!(id in prev)) {
          return prev
        }
        const next = { ...prev }
        delete next[id]
        return next
      })
      if (payload.settings !== undefined) {
        setFormResetCounters((prev) => ({ ...prev, [id]: (prev[id] ?? 0) + 1 }))
      }
    },
    onError: (error, { id }) => {
      setSaveErrors((prev) => ({ ...prev, [id]: error }))
    },
  })

  const saveComponentSettings = async (pluginId: string, patch: Record<string, unknown>) => {
    const item = await api.savePlugin(pluginId, { settings: patch })
    return updatePluginCache(item)
  }

  const recordActionData = (
    pluginId: string,
    action: string,
    res: PluginActionResponse | null,
  ) => {
    setActionData((prev) => ({
      ...prev,
      [pluginId]: { ...(prev[pluginId] ?? {}), [action]: res === null ? null : (res.data ?? null) },
    }))
  }

  if (pluginsQuery.isPending) {
    return (
      <p className="meta" role="status">
        正在加载插件…
      </p>
    )
  }
  if (pluginsQuery.error) {
    return <ErrorAlert error={pluginsQuery.error} />
  }

  return (
    <section className="settings-page">
      <div className="page-header">
        <h1>插件</h1>
        <span className="meta">开关在重启后生效；设置保存后立即生效</span>
      </div>

      <div className="settings-grid">
        <aside className="settings-sidebar">
          <div className="card-header">
            <h2>内置插件</h2>
          </div>
          {plugins.length === 0 && <p className="meta">还没有内置插件。</p>}
          <ul className="settings-list">
            {plugins.map((plugin) => (
              <li
                key={plugin.id}
                className={plugin.id === current?.id ? 'settings-profile selected' : 'settings-profile'}
              >
                <button
                  type="button"
                  className="settings-profile-main"
                  onClick={() => setChosen(plugin.id)}
                  aria-pressed={plugin.id === current?.id}
                >
                  <span className="settings-profile-name">
                    {plugin.name} <span className="settings-tech">{plugin.id}</span>
                  </span>
                  <span className="settings-tech">{plugin.description}</span>
                </button>
                <div className="settings-profile-actions">
                  <label className="plugin-switch" title={plugin.enabled ? '已开启' : '已关闭'}>
                    <input
                      type="checkbox"
                      checked={plugin.enabled}
                      aria-label={`开启 ${plugin.name}`}
                      disabled={save.isPending}
                      onChange={(event) =>
                        save.mutate({ id: plugin.id, payload: { enabled: event.target.checked } })
                      }
                    />
                  </label>
                </div>
                <PluginStatus plugin={plugin} />
              </li>
            ))}
          </ul>
          {Object.entries(saveErrors).map(([pluginId, err]) => (
            <SaveError
              key={pluginId}
              error={err}
              prefix={`${plugins.find((item) => item.id === pluginId)?.name ?? pluginId} 保存失败：`}
            />
          ))}
        </aside>

        {current !== undefined && (
          <div className="settings-form">
            <div className="card-header">
              <h2>{current.name}</h2>
              <span className="settings-tech">{current.id}</span>
            </div>
            <p className="meta">{current.description}</p>
            <PluginStatus plugin={current} />
            {current.error !== null && (
              <p className="error" role="alert">
                加载失败：{current.error}
              </p>
            )}
            {current.error === null && (
              <>
                <PluginForm
                  key={`${current.id}:${formResetCounters[current.id] ?? 0}`}
                  plugin={current}
                  saving={save.isPending}
                  onSave={(payload) => save.mutate({ id: current.id, payload })}
                />
                <SaveError
                  error={saveErrors[current.id] ?? null}
                  prefix="保存失败："
                />
                <SettingsButtons
                  key={current.id}
                  plugin={current}
                  onResult={(action, res) => recordActionData(current.id, action, res)}
                />
                <PluginComponentSlot
                  key={`slot:${current.id}`}
                  plugin={current}
                  save={(patch) => saveComponentSettings(current.id, patch)}
                  actionData={actionData[current.id]}
                />
              </>
            )}
          </div>
        )}
      </div>
    </section>
  )
}

function PluginStatus({ plugin }: { plugin: PluginListItem }) {
  return (
    <span className="meta plugin-status">
      {plugin.active ? '运行中' : plugin.enabled ? '未运行' : '已关闭'}
      {plugin.enabled !== plugin.active && ' · 重启后生效'}
    </span>
  )
}

function SaveError({ error, prefix }: { error: unknown; prefix: string }) {
  if (error === null || error === undefined) {
    return null
  }
  const fields = error instanceof ApiError ? (error.details?.fields ?? []) : []
  return (
    <div className="error settings-errors" role="alert">
      <p>
        {prefix}
        {fields.length > 0 ? '插件拒绝了这些设置' : pluginErrorMessage(error)}
      </p>
      {fields.length > 0 && (
        <ul>
          {fields.map((field: ValidationField) => (
            <li key={field.field}>
              {field.message} <span className="settings-tech">{field.field}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

type FormProps = {
  plugin: PluginListItem
  saving: boolean
  onSave: (payload: PluginUpdate) => void
}

function PluginForm({ plugin, saving, onSave }: FormProps) {
  const [draft, setDraft] = useState<Record<string, unknown>>(() => draftFromSettings(plugin))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    onSave(settingsUpdate(plugin.fields, plugin.settings, draft, plugin.secret_keys))
  }
  if (plugin.fields.length === 0) {
    return <p className="meta">这个插件没有可配置的设置。</p>
  }
  return (
    <form className="plugin-form" onSubmit={submit}>
      {plugin.fields.map((field) => (
        <SettingInput
          key={field.key}
          field={field}
          secret={isSecretField(field, plugin.secret_keys)}
          value={draft[field.key]}
          disabled={saving}
          hint={typeof plugin.settings[`${field.key}_hint`] === 'string' ? String(plugin.settings[`${field.key}_hint`]) : ''}
          onChange={(value) => setDraft({ ...draft, [field.key]: value })}
        />
      ))}
      <div>
        <button type="submit" className="settings-mini" disabled={saving}>
          {saving ? '保存中…' : '保存设置'}
        </button>
      </div>
    </form>
  )
}

function draftFromSettings(plugin: PluginListItem): Record<string, unknown> {
  const draft: Record<string, unknown> = {}
  for (const field of plugin.fields) {
    const value = plugin.settings[field.key]
    // A secret comes back empty with its hint beside it; the field starts empty.
    draft[field.key] = isSecretField(field, plugin.secret_keys) ? '' : value
  }
  return draft
}

/** A number field's input: the number, or null when the author cleared it. */
function numberOrCleared(type: PluginField['type'], raw: string): unknown {
  if (type !== 'number') {
    return raw
  }
  return raw === '' ? null : Number(raw)
}

type InputProps = {
  field: PluginField
  secret: boolean
  value: unknown
  disabled: boolean
  hint: string
  onChange: (value: unknown) => void
}

function SettingInput({ field, secret, value, disabled, hint, onChange }: InputProps) {
  const label = (
    <>
      {field.label} <span className="settings-tech">{field.key}</span>
    </>
  )
  const describedBy = field.description ? `${field.key}-description` : undefined
  if (field.type === 'switch') {
    return (
      <label className="plugin-switch" title={field.description || undefined}>
        <input
          type="checkbox"
          checked={value === true}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        {label}
      </label>
    )
  }
  if (field.type === 'select' || field.type === 'model') {
    const selected = typeof value === 'string' ? value : ''
    const missingOption = selected !== '' && !field.options.includes(selected)
    return (
      <label title={field.description || undefined}>
        {label}
        <select
          value={selected}
          disabled={disabled}
          aria-describedby={describedBy}
          onChange={(event) => onChange(event.target.value)}
        >
          <option value="">（未选择）</option>
          {missingOption && <option value={selected}>{`${selected}（当前不可用）`}</option>}
          {field.options.map((option) => (
            <option key={option} value={option}>
              {option}
            </option>
          ))}
        </select>
      </label>
    )
  }
  return (
    <label title={field.description || undefined}>
      {label}
      <input
        type={secret ? 'password' : field.type === 'number' ? 'number' : 'text'}
        step={field.type === 'number' ? 'any' : undefined}
        autoComplete="off"
        disabled={disabled}
        value={typeof value === 'string' || typeof value === 'number' ? value : ''}
        placeholder={secret ? (hint ? `已保存 …${hint}，留空保持不变` : '尚未设置') : undefined}
        aria-describedby={describedBy}
        onChange={(event) => onChange(numberOrCleared(field.type, event.target.value))}
      />
      {field.description && (
        <span id={describedBy} className="meta">
          {field.description}
        </span>
      )}
    </label>
  )
}

/** The buttons a plugin puts on its own settings page: no round, no media. */
function SettingsButtons({
  plugin,
  onResult,
}: {
  plugin: PluginListItem
  onResult: (action: string, res: PluginActionResponse | null) => void
}) {
  const buttons = plugin.buttons.filter((button) => button.placement === 'settings')
  if (buttons.length === 0) {
    return null
  }
  return (
    <div className="plugin-form">
      <h3>插件操作</h3>
      <div className="round-plugins">
        {buttons.map((button) => (
          <PluginActionButton
            key={button.action}
            pluginId={plugin.id}
            button={button}
            target={{}}
            buttonClass="settings-mini"
            disabled={!plugin.active}
            onResult={(res) => onResult(button.action, res)}
          />
        ))}
      </div>
    </div>
  )
}

function PluginComponentSlot({
  plugin,
  save,
  actionData,
}: {
  plugin: PluginListItem
  save: PluginSettingsProps['save']
  actionData: PluginSettingsProps['actionData']
}) {
  if (!plugin.has_settings_component) {
    return null
  }
  const Component = hasSettingsComponent(plugin.id) ? settingsComponents[plugin.id] : undefined
  if (Component === undefined) {
    return (
      <p className="settings-banner" role="status">
        这个插件带自己的设置界面，但当前的前端构建里没有它，需要重新构建前端；其余设置仍可使用。
      </p>
    )
  }
  return <Component plugin={plugin} save={save} actionData={actionData} />
}
