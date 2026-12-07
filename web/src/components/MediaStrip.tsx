import type { ComponentType } from 'react'

import type { PluginMedia } from '../api/client'
import { groupRoundMedia } from '../lib/plugins'
import { roundMediaRenderers, type RoundMediaRendererProps } from '../plugins/registry'

type MediaStripProps = {
  media: ReadonlyArray<PluginMedia>
  worldId?: string
  interactionId?: string | null
  pluginData?: Readonly<Record<string, Record<string, unknown>>>
  renderers?: Readonly<Record<string, ComponentType<RoundMediaRendererProps>>>
}

/**
 * Media a plugin made for a round.
 *
 * A plugin registered in `roundMediaRenderers` owns all of its media and
 * opaque metadata for that round; every other plugin keeps the default strip
 * of images and non-preloaded audio elements.
 */
export function MediaStrip({
  media,
  worldId,
  interactionId,
  pluginData,
  renderers = roundMediaRenderers,
}: MediaStripProps) {
  const groups = groupRoundMedia(media, pluginData)
  const hasVisibleContent = groups.some(
    (group) =>
      (worldId && interactionId && Object.hasOwn(renderers, group.plugin)) ||
      group.media.some((item) => item.type.startsWith('image/') || item.type.startsWith('audio/')),
  )
  if (!hasVisibleContent) {
    return null
  }
  return (
    <div className="round-media" aria-label="本轮媒体">
      {groups.map((group) => {
        const Renderer =
          worldId && interactionId && Object.hasOwn(renderers, group.plugin)
            ? renderers[group.plugin]
            : undefined
        if (Renderer !== undefined && worldId && interactionId) {
          return (
            <Renderer
              key={group.plugin}
              worldId={worldId}
              interactionId={interactionId}
              media={group.media}
              pluginData={group.pluginData}
            />
          )
        }
        return group.media.map((item) =>
          item.type.startsWith('image/') ? (
            <img key={item.url} src={item.url} alt="" loading="lazy" />
          ) : item.type.startsWith('audio/') ? (
            <audio key={item.url} src={item.url} controls preload="none" />
          ) : null,
        )
      })}
    </div>
  )
}
