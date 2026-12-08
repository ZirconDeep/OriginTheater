import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createElement } from 'react'
import { renderToString } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'

import { api, type PluginActionResponse } from '../api/client.ts'
import { type PluginActionTarget } from './pluginAction.ts'
import { usePluginButton } from './usePluginButton.ts'

/**
 * The plugin button hook, without a DOM. It is rendered once on the server,
 * where it starts idle and stays so: a state update has no visible result
 * there. What can be seen is what the hook does: which requests are sent,
 * with what, and whether the signal a request was given gets aborted.
 * (Stopping the request when the button's page goes away happens in an
 * effect, which never runs on the server.)
 */

type Sent = { pluginId: string; action: string; body: unknown; signal: AbortSignal | undefined }
type Stopped = { pluginId: string; action: string; body: unknown }

const empty: PluginActionResponse = { text: null, media: [] }
const target: PluginActionTarget = { world_id: 'w', round: 3 }

/** Replace both plugin requests with fakes that record what they are asked, and answer as told. */
function fakeRequests() {
  const sent: Sent[] = []
  const stopped: Stopped[] = []
  let answer: (index: number) => Promise<PluginActionResponse> = () => Promise.resolve(empty)
  api.runPluginAction = (pluginId, action, body, signal) => {
    sent.push({ pluginId, action, body, signal })
    return answer(sent.length - 1)
  }
  api.cancelPluginAction = (pluginId, action, body) => {
    stopped.push({ pluginId, action, body })
    return Promise.resolve({ requested: true })
  }
  return { sent, stopped, answer: (next: typeof answer) => (answer = next) }
}

type View = ReturnType<typeof usePluginButton>

/**
 * The hook as a button sees it. A server render has nothing to show for it, so
 * the component hands it to its caller through a render prop.
 */
function button(
  pluginId: string,
  action: string,
  target: PluginActionTarget,
  onResult?: (result: PluginActionResponse | null) => void,
): View {
  let view: View | undefined
  function Probe({ render }: { render: (view: View) => null }) {
    return render(usePluginButton(pluginId, action, target, onResult))
  }
  renderToString(
    createElement(
      QueryClientProvider,
      { client: new QueryClient() },
      createElement(Probe, {
        render: (seen: View) => {
          view = seen
          return null
        },
      }),
    ),
  )
  return view!
}

function deferred<T>(): { promise: Promise<T>; resolve: (value: T) => void; reject: (error: unknown) => void } {
  let resolve: (value: T) => void = () => {}
  let reject: (error: unknown) => void = () => {}
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

/** Lets queued promise callbacks run, a few turns. */
async function turns(count = 10) {
  for (let turn = 0; turn < count; turn += 1) {
    await Promise.resolve()
  }
}

test('a run cancelled while it still waits in the queue is dropped on the spot: the server is not asked', async () => {
  const fake = fakeRequests()
  // Two runs that never answer take both slots of the shared queue.
  const gates = [deferred<PluginActionResponse>(), deferred<PluginActionResponse>()]
  fake.answer((index) => gates[index].promise)
  button('image', 'a', target).start({})
  button('image', 'b', target).start({})
  await turns()
  assert.equal(fake.sent.length, 2)

  const waiting = button('image', 'c', target)
  waiting.start({})
  assert.equal(fake.sent.length, 2)  // it waits behind the two runs

  waiting.cancel()
  assert.equal(fake.stopped.length, 0)  // nothing was sent, so there is nothing to ask the server to stop
  assert.equal(fake.sent[0].signal?.aborted, false)  // nor are the others touched

  gates[0].resolve(empty)
  await turns()
  assert.equal(fake.sent.length, 2)  // a slot is free now; the cancelled run does not take it

  gates[1].resolve(empty)
  await turns()
})

test('a run that left the queue is cancelled by asking the server; the request itself is left alone', async () => {
  for (const [target, cancelBody] of [
    [{ world_id: 'w', round: 3 }, { world_id: 'w', round: 3 }], // a button on a story round
    [{}, {}], // a button on the settings page
  ] as const) {
    const fake = fakeRequests()
    const gate = deferred<PluginActionResponse>()
    fake.answer(() => gate.promise)
    const view = button('image', 'make', target)

    view.start({ seed: 'a' })
    await turns()
    assert.equal(fake.sent.length, 1) // a slot was free, so the request left
    assert.deepEqual(fake.sent[0].body, { ...target, arguments: { seed: 'a' } })

    view.cancel()
    // What names the run, and never the arguments: extra fields are refused.
    assert.deepEqual(fake.stopped, [{ pluginId: 'image', action: 'make', body: cancelBody }])
    // The request is not aborted: it ends as the server says it did.
    assert.equal(fake.sent[0].signal?.aborted, false)

    gate.resolve(empty)
    await turns()
  }
})

test('onResult receives successful payloads, clears with null on failure, and ignores stale runs', async () => {
  const fake = fakeRequests()
  const gates = [deferred<PluginActionResponse>(), deferred<PluginActionResponse>()]
  fake.answer((index) => gates[index].promise)
  const seen: Array<PluginActionResponse | null> = []
  const view = button('speech', 'check', {}, (result) => seen.push(result))

  // Start first run, then start second run before the first resolves: first is stale.
  view.start({})
  view.start({})
  await turns()
  assert.equal(fake.sent.length, 2)

  gates[0].resolve({ text: 'stale', media: [], data: { voices: ['old'] } })
  await turns()
  assert.deepEqual(seen, [])

  const fresh: PluginActionResponse = { text: 'ok', media: [], data: { voices: ['new'] } }
  gates[1].resolve(fresh)
  await turns()
  assert.deepEqual(seen, [fresh])

  // A subsequent failure clears the cached result with null.
  const failing = deferred<PluginActionResponse>()
  fake.answer(() => failing.promise)
  view.start({})
  await turns()
  failing.reject(new Error('boom'))
  await turns()
  assert.deepEqual(seen, [fresh, null])
})
