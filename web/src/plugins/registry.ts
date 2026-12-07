import type { ComponentType } from 'react'

import type { PluginListItem, PluginMedia } from '../api/client'

/**
 * What a plugin's own settings component receives: its plugin and a way to
 * save its own keys. The data lives in the same settings as the form; a
 * component only ever writes the keys it owns.
 */
export type PluginSettingsProps = {
  plugin: PluginListItem
  /** Merge a partial settings patch into the plugin's stored settings. */
  save: (patch: Record<string, unknown>) => Promise<unknown>
  /** Latest structured `data` returned by each settings-page action button. */
  actionData?: Readonly<Record<string, Record<string, unknown> | null | undefined>>
}

/**
 * What a plugin's own round media renderer receives: the round identity, every
 * whitelisted media file this plugin produced for that interaction, and the
 * plugin's own opaque metadata JSON (if it stored one via `put_meta`).
 */
export type RoundMediaRendererProps = {
  worldId: string
  interactionId: string
  media: ReadonlyArray<PluginMedia>
  pluginData: Record<string, unknown> | undefined
}

/**
 * The plugins that bring a front-end component for their settings page.
 *
 * Built-in plugins register here statically; the map is empty until the first
 * plugin needs a component. When the server says a plugin has one and this
 * build lacks it, the settings page says so.
 */
export const settingsComponents: Readonly<Record<string, ComponentType<PluginSettingsProps>>> = {
}

/**
 * The plugins that bring their own renderer for media produced on a story round.
 *
 * A plugin absent from this map keeps the host's default `MediaStrip` display
 * of images and audio elements; a registered plugin owns all of its output.
 */
export const roundMediaRenderers: Readonly<Record<string, ComponentType<RoundMediaRendererProps>>> = {
}

export function hasSettingsComponent(pluginId: string): boolean {
  return Object.hasOwn(settingsComponents, pluginId)
}
