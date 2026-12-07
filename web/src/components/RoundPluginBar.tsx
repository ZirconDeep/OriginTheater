import type { PluginListItem } from '../api/client'
import { PluginActionButton } from './PluginActionButton'

type BarProps = {
  worldId: string
  round: number
  /** The interaction that wrote this round; without it no button is shown. */
  interactionId: string | null
  plugins: ReadonlyArray<PluginListItem> | undefined
}

/**
 * The buttons plugins put on a story round. Only a round the director wrote
 * has an interaction to attach work to, so a hand-written round shows none.
 */
export function RoundPluginBar({ worldId, round, interactionId, plugins }: BarProps) {
  const buttons = (plugins ?? [])
    .filter((plugin) => plugin.active)
    .flatMap((plugin) =>
      plugin.buttons
        .filter((button) => button.placement === 'round')
        .map((button) => ({ plugin, button })),
    )
  if (interactionId === null || buttons.length === 0) {
    return null
  }
  return (
    <div className="round-plugins" aria-label="本轮可用的插件">
      {buttons.map(({ plugin, button }) => (
        <PluginActionButton
          key={`${plugin.id}/${button.action}`}
          pluginId={plugin.id}
          button={button}
          target={{ world_id: worldId, round }}
          buttonClass="history-action"
        />
      ))}
    </div>
  )
}
