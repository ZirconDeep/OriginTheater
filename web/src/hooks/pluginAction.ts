import { api, type PluginActionResponse } from '../api/client.ts'
import { SlotQueue } from '../lib/slotQueue.ts'

/**
 * Plugin buttons run at most two at a time, in arrival order, to avoid
 * stacking heavy local actions (image/TTS/subagent) at once.
 */
const queue = new SlotQueue(2)

/** A button on a story round names its world and round; a settings-page button sends neither. */
export type PluginActionBody = {
  world_id?: string
  round?: number
  arguments: Record<string, unknown>
}

/** What names a run, and so what a cancel names too. */
export type PluginActionTarget = Pick<PluginActionBody, 'world_id' | 'round'>

/** The request a run makes; tests pass their own. */
export type ActionRequest = typeof api.runPluginAction

/**
 * Queue one button's action; `signal` is the caller's own abort. `onSend` runs
 * when the request actually leaves the queue, not when the button was clicked;
 * a run aborted while it still waits never leaves.
 */
export function enqueuePluginAction(
  pluginId: string,
  action: string,
  body: PluginActionBody,
  signal: AbortSignal,
  onSend: () => void,
  request: ActionRequest = api.runPluginAction,
): Promise<PluginActionResponse> {
  return queue.run(() => {
    if (signal.aborted) {
      return Promise.reject(
        new DOMException('The action was cancelled before its request left the queue', 'AbortError'),
      )
    }
    onSend()
    return request(pluginId, action, body, signal)
  })
}
