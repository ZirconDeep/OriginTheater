import assert from 'node:assert/strict'
import { test } from 'node:test'

import { ApiError } from '../api/client.ts'
import {
  argumentFields,
  draftPayload,
  groupRoundMedia,
  initialDraft,
  isCancelledAction,
  isNotRunning,
  isRemoteRunning,
  isSecretField,
  pluginErrorMessage,
  reduceButton,
  settingsPayload,
  settingsUpdate,
  type ArgumentSchema,
  type ButtonEvent,
  type ButtonState,
} from './plugins.ts'
import type { PluginField } from '../api/client.ts'
import { SlotQueue } from './slotQueue.ts'
import { enqueuePluginAction, type ActionRequest } from '../hooks/pluginAction.ts'

const schema: ArgumentSchema = {
  type: 'object',
  properties: {
    voice: { type: 'string', title: '音色', description: '谁来说' },
    take: { type: 'integer', title: '次数', default: 1 },
    slow: { type: 'boolean', title: '慢速', default: false },
    mood: { type: 'string', enum: ['平静', '激动'], title: '情绪', default: '平静' },
  },
  required: ['voice'],
}

const idle: ButtonState = { phase: 'idle' }
const cancelled: ButtonState = { phase: 'cancelled', text: '操作已取消' }
const cancelRequested: ButtonState = { phase: 'cancelled', text: '已发送取消请求' }
const queued = reduceButton(idle, { type: 'queued' })
/** A run whose request has left the queue. */
const running = reduceButton(queued, { type: 'start' })
/** A run the server says is going, which this page is not waiting for. */
const remote = reduceButton(running, { type: 'remote' })

test('a button goes idle → queued → running → done or failed, and back to idle', () => {
  assert.deepEqual(queued, { phase: 'queued' })
  assert.deepEqual(running, { phase: 'running' })
  // Nothing was clicked, so nothing can leave the queue.
  assert.deepEqual(reduceButton(idle, { type: 'start' }), idle)

  const done = reduceButton(running, { type: 'succeeded', text: '好了' })
  assert.deepEqual(done, { phase: 'done', text: '好了' })
  assert.deepEqual(reduceButton(done, { type: 'reset' }), idle)

  const failed = reduceButton(running, { type: 'failed', message: '插件出错' })
  assert.deepEqual(failed, { phase: 'failed', message: '插件出错' })
  // After a result or a failure the next click starts over.
  assert.deepEqual(reduceButton(failed, { type: 'queued' }), queued)
  assert.deepEqual(reduceButton(done, { type: 'queued' }), queued)
})

test('a click while the button is queued or running is ignored', () => {
  const busy: ButtonState[] = [{ phase: 'queued' }, running, { phase: 'running', remote: true }]
  for (const state of busy) {
    assert.deepEqual(reduceButton(state, { type: 'queued' }), state)
  }
  assert.deepEqual(reduceButton(running, { type: 'start' }), running)
})

test("a late event from an earlier run does not touch the one being waited for", () => {
  const first = reduceButton(reduceButton(idle, { type: 'queued', token: 1 }), { type: 'start', token: 1 })
  assert.deepEqual(reduceButton(first, { type: 'succeeded', text: 'mine', token: 1 }), { phase: 'done', text: 'mine' })

  // The second run still waits in the queue when the first one's request leaves it.
  const second = reduceButton({ phase: 'idle' }, { type: 'queued', token: 2 })
  assert.deepEqual(reduceButton(second, { type: 'start', token: 1 }), second)
  const secondRunning = reduceButton(second, { type: 'start', token: 2 })
  assert.deepEqual(secondRunning, { phase: 'running', token: 2 })
  for (const event of [
    { type: 'succeeded', text: 'late', token: 1 },
    { type: 'failed', message: 'late', token: 1 },
    { type: 'cancelled', token: 1 },
  ] as ButtonEvent[]) {
    assert.deepEqual(reduceButton(secondRunning, event), secondRunning)
  }
  assert.deepEqual(reduceButton(secondRunning, { type: 'succeeded', text: 'mine', token: 2 }), {
    phase: 'done',
    text: 'mine',
  })
})

test('a run the server says is already going is remote: cancellable, but with no result to wait for', () => {
  assert.deepEqual(remote, { phase: 'running', remote: true })

  // No request of this page is out, so nothing can come back from one.
  for (const event of [
    { type: 'succeeded', text: 'late' },
    { type: 'failed', message: 'late' },
    { type: 'cancelled' },
  ] as ButtonEvent[]) {
    assert.deepEqual(reduceButton(remote, event), remote)
  }
  // Only a request of this page that is out can hear of such a run.
  for (const state of [idle, queued, { phase: 'done', text: '好了' }] as ButtonState[]) {
    assert.deepEqual(reduceButton(state, { type: 'remote' }), state)
  }
})

test('a remote cancel reports cancel requested and unlocks the button', () => {
  assert.deepEqual(reduceButton(remote, { type: 'cancelRequested' }), cancelRequested)
  // The request of this page ended as cancelled.
  assert.deepEqual(reduceButton(running, { type: 'cancelled' }), cancelled)
  // A queued run is dropped where it stands; nothing was sent.
  assert.deepEqual(reduceButton(queued, { type: 'cancelled' }), cancelled)
})

test("while the page waits for its own request, the cancel's answers do not end the run", () => {
  // The server took the cancel: the request itself is about to end as cancelled.
  assert.deepEqual(reduceButton(running, { type: 'cancelRequested' }), running)
  // The cancel found nothing running: the request's own answer is on its way.
  assert.deepEqual(reduceButton(running, { type: 'notRunning' }), running)
  // A remote run that had ended by itself is the one case with nothing left to wait for.
  assert.deepEqual(reduceButton(remote, { type: 'notRunning' }), idle)
})

test('a cancel the server refuses leaves the run going, and only says why the cancel failed', () => {
  const refused: ButtonEvent = { type: 'cancelFailed', message: '插件拒绝了这次取消' }
  const why = { cancelError: '插件拒绝了这次取消' }

  // Whoever started the run, it goes on; the task is still running, so the button says so.
  const local = reduceButton(running, refused)
  assert.deepEqual(local, { phase: 'running', ...why })
  const elsewhere = reduceButton(remote, refused)
  assert.deepEqual(elsewhere, { phase: 'running', remote: true, ...why })

  // The request itself still says how its run ended.
  assert.deepEqual(reduceButton(local, { type: 'succeeded', text: '好了' }), { phase: 'done', text: '好了' })
  assert.deepEqual(reduceButton(local, { type: 'cancelled' }), cancelled)
  assert.deepEqual(reduceButton(local, { type: 'failed', message: '插件出错' }), {
    phase: 'failed',
    message: '插件出错',
  })
  // A remote run can be asked to stop again.
  assert.deepEqual(reduceButton(elsewhere, { type: 'cancelRequested' }), cancelRequested)
  assert.deepEqual(reduceButton(elsewhere, { type: 'notRunning' }), idle)
})

test("the cancel's answers only touch a run that is going", () => {
  const notGoing: ButtonState[] = [idle, queued, { phase: 'done', text: '好了' }, { phase: 'failed', message: '插件出错' }]
  const answers: ButtonEvent[] = [
    { type: 'cancelRequested' },
    { type: 'notRunning' },
    { type: 'cancelFailed', message: '插件拒绝了这次取消' },
  ]
  for (const state of notGoing) {
    for (const event of answers) {
      assert.deepEqual(reduceButton(state, event), state)
    }
  }
})

test('a remote run keeps the token of the request that heard of it', () => {
  const heard = reduceButton(reduceButton({ phase: 'queued', token: 1 }, { type: 'start', token: 1 }), {
    type: 'remote',
  })
  assert.deepEqual(heard, { phase: 'running', token: 1, remote: true })
  // So its own cancel's answers apply to it, and nobody else's do.
  assert.deepEqual(reduceButton(heard, { type: 'cancelRequested', token: 1 }), cancelRequested)
  assert.deepEqual(reduceButton(heard, { type: 'notRunning', token: 2 }), heard)
})

test("a cancel's answers for an earlier run never touch the run clicked after it", () => {
  // Run 1 was asked to stop while going; its cancel's answers arrive after run 2 was clicked.
  const second: ButtonState[] = [
    { phase: 'queued', token: 2 },
    { phase: 'running', token: 2 },
    { phase: 'running', token: 2, remote: true },
  ]
  const late: ButtonEvent[] = [
    { type: 'cancelRequested', token: 1 },
    { type: 'notRunning', token: 1 },
    { type: 'cancelFailed', message: 'late', token: 1 },
  ]
  for (const state of second) {
    for (const event of late) {
      assert.deepEqual(reduceButton(state, event), state)
    }
  }
  // Run 2's own answers do apply to it.
  assert.deepEqual(reduceButton(second[1], { type: 'cancelFailed', message: 'mine', token: 2 }), {
    phase: 'running',
    token: 2,
    cancelError: 'mine',
  })
  assert.deepEqual(reduceButton(second[2], { type: 'cancelRequested', token: 2 }), cancelRequested)
  assert.deepEqual(reduceButton(second[2], { type: 'notRunning', token: 2 }), idle)
})

test("the server's answers to a run and to a cancel are told apart by status and reason", () => {
  const answer = (status: number, reason: string) =>
    new ApiError(status, { code: 'conflict', message: 'x' }, { reason })

  // The right status, the right reason, and both at once.
  for (const [told, status, reason] of [
    [isCancelledAction, 409, 'cancelled'],
    [isRemoteRunning, 409, 'in_progress'],
    [isNotRunning, 404, 'not_running'],
  ] as const) {
    assert.equal(told(answer(status, reason)), true)
    for (const other of [answer(status === 404 ? 409 : 404, reason), answer(status, 'busy'), new Error('boom')]) {
      assert.equal(told(other), false)
    }
  }
})

test('argument fields follow the declared schema: kind, title and requirement', () => {
  const fields = argumentFields(schema)

  assert.deepEqual(
    fields.map((field) => [field.key, field.kind, field.required]),
    [
      ['voice', 'text', true],
      ['take', 'number', false],
      ['slow', 'switch', false],
      ['mood', 'select', false],
    ],
  )
  assert.equal(fields[0].description, '谁来说')
  assert.deepEqual(fields[3].options, ['平静', '激动'])
})

test('the initial draft holds each declared default and nothing more', () => {
  assert.deepEqual(initialDraft(schema), { take: 1, slow: false, mood: '平静' })
  assert.deepEqual(initialDraft({ type: 'object', properties: {} }), {})
})

test('the payload carries only declared keys whose value left its default', () => {
  const draft = { ...initialDraft(schema), voice: '甲', take: 1, slow: true, mood: '平静', extra: 'no' }

  const { arguments: payload, missing } = draftPayload(schema, draft)

  assert.deepEqual(payload, { voice: '甲', slow: true })
  assert.deepEqual(missing, [])
})

test('an empty text is left out of the payload, a zero is not', () => {
  const { arguments: payload } = draftPayload(schema, { ...initialDraft(schema), voice: '甲', take: 0 })

  assert.deepEqual(payload, { voice: '甲', take: 0 })
})

test('a missing required argument is named and the payload is not sent', () => {
  const missing = draftPayload(schema, { ...initialDraft(schema), voice: '' })

  assert.deepEqual(missing, { arguments: {}, missing: ['voice'] })
})

test('a button without arguments always has a valid draft', () => {
  assert.deepEqual(draftPayload({ type: 'object', properties: {} }, {}), { arguments: {}, missing: [] })
})

test('plugin failures are explained in the author\'s language', () => {
  const notConfigured = new ApiError(409, { code: 'conflict', message: 'x' }, { reason: 'not_configured' })
  const busy = new ApiError(409, { code: 'conflict', message: 'x' }, { reason: 'busy' })
  const disabled = new ApiError(409, { code: 'conflict', message: 'x' }, { reason: 'plugin_not_running' })
  const failed = new ApiError(
    500,
    { code: 'plugin_action_failed', message: 'x' },
    { message: '没有可用的音色' },
  )

  assert.match(pluginErrorMessage(notConfigured), /设置页/)
  assert.match(pluginErrorMessage(busy), /稍候/)
  assert.match(pluginErrorMessage(disabled), /重启/)
  assert.equal(pluginErrorMessage(failed), '插件动作失败：没有可用的音色')
  assert.equal(pluginErrorMessage(null), '')
  assert.equal(pluginErrorMessage(new Error('boom')), 'boom')
})

test('the slot queue runs at most two tasks at once and keeps the arrival order', async () => {
  const queue = new SlotQueue(2)
  const events: string[] = []
  const gates = {
    a: deferred(),
    b: deferred(),
  }
  const task = (name: string, gate?: Promise<void>) => async () => {
    events.push(`start ${name}`)
    if (gate) await gate
    events.push(`end ${name}`)
    return name
  }

  const first = queue.run(task('a', gates.a.promise))
  const second = queue.run(task('b', gates.b.promise))
  const third = queue.run(task('c'))
  for (let turn = 0; turn < 5; turn += 1) {
    await Promise.resolve()
  }
  assert.deepEqual(events, ['start a', 'start b'])  // c waits: both slots are taken

  gates.a.resolve()
  for (let turn = 0; turn < 5; turn += 1) {
    await Promise.resolve()
  }
  assert.deepEqual(events, ['start a', 'start b', 'end a', 'start c', 'end c'])

  gates.b.resolve()
  assert.deepEqual(await Promise.all([first, second, third]), ['a', 'b', 'c'])
  assert.deepEqual(events, ['start a', 'start b', 'end a', 'start c', 'end c', 'end b'])
})

function deferred(): { promise: Promise<void>; resolve: () => void } {
  let resolve: () => void = () => {}
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

test('a slot is freed when a task fails', async () => {
  const queue = new SlotQueue(1)

  await assert.rejects(
    queue.run(async () => {
      throw new Error('boom')
    }),
    /boom/,
  )
  assert.equal(await queue.run(async () => 'next'), 'next')
})

test('the settings form submits only its declared keys, and a secret only when typed', () => {
  const fields = [
    { key: 'base_url', type: 'text' },
    { key: 'api_key', type: 'secret' },
    { key: 'cache', type: 'switch' },
  ] as unknown as PluginField[]
  const current = { base_url: 'http://a', api_key: '', api_key_hint: '1234', cache: true, casting: { k: 'B' } }

  const untouched = settingsPayload(fields, current, {
    base_url: 'http://a',
    api_key: '',
    cache: true,
  })
  const edited = settingsPayload(fields, current, {
    base_url: 'http://b',
    api_key: '',
    cache: false,
    casting: { k: 'C' },  // the component's key: not the form's to write
  })
  const typed = settingsPayload(fields, current, { api_key: 'sk-new-key' })

  assert.deepEqual(untouched, {})
  assert.deepEqual(edited, { base_url: 'http://b', cache: false })
  assert.deepEqual(typed, { api_key: 'sk-new-key' })
})

test('the settings form sends its changed keys under settings, the shape the endpoint takes', () => {
  // PUT /api/plugins/{id} takes {enabled?, settings?} and refuses any other key.
  // Sending the flat settings record made every save fail with "Extra inputs are not permitted".
  const fields = [{ key: 'model', type: 'model' }] as unknown as PluginField[]

  const chosen = settingsUpdate(fields, {}, { model: 'ollama' })
  const untouched = settingsUpdate(fields, {}, {})

  assert.deepEqual(chosen, { settings: { model: 'ollama' } })
  assert.deepEqual(untouched, { settings: {} })
})

test('a failed action names the argument the plugin rejected and the settings that are missing', () => {
  const rejected = new ApiError(
    422,
    { code: 'invalid_request', message: 'The plugin rejected an argument' },
    { fields: [{ field: 'voice', message: 'must name one of the installed voices' }] },
  )
  const notConfigured = new ApiError(409, { code: 'conflict', message: 'x' }, { reason: 'not_configured', missing: ['base_url', 'api_key'] })

  assert.match(pluginErrorMessage(rejected), /voice/)
  assert.match(pluginErrorMessage(rejected), /must name/)
  assert.match(pluginErrorMessage(notConfigured), /base_url、api_key/)
})

test('a failure reason from the server is shown in Chinese words with the reason kept', () => {
  const failure = new ApiError(500, { code: 'plugin_action_failed', message: 'x' }, { message: 'ConnectionError' })

  assert.equal(pluginErrorMessage(failure), '插件动作失败：ConnectionError')
})

test('a required choice without a default offers an explicit empty option', () => {
  const schema: ArgumentSchema = {
    type: 'object',
    properties: { voice: { type: 'string', enum: ['甲', '乙'], title: '音色' } },
    required: ['voice'],
  }

  assert.deepEqual(initialDraft(schema), {})
  assert.deepEqual(draftPayload(schema, {}), { arguments: {}, missing: ['voice'] })
  assert.deepEqual(draftPayload(schema, { voice: '甲' }), { arguments: { voice: '甲' }, missing: [] })
})

/** Lets queued promise callbacks run, a few turns. */
async function turns(count = 10) {
  for (let turn = 0; turn < count; turn += 1) {
    await Promise.resolve()
  }
}

test('a queued request leaves when a slot frees, in arrival order', async () => {
  const left: string[] = []
  const gates = [deferred(), deferred(), deferred(), deferred()]
  const request: ActionRequest = async (pluginId) => {
    await gates[Number(pluginId)].promise
    return { text: null, media: [] }
  }
  const run = (pluginId: string, signal = new AbortController().signal) =>
    enqueuePluginAction(pluginId, 'act', { arguments: {} }, signal, () => left.push(pluginId), request)

  const runs = ['0', '1', '2', '3'].map((pluginId) => run(pluginId))
  await turns()
  assert.deepEqual(left, ['0', '1'])  // the others wait: both slots are taken

  gates[0].resolve()
  await turns()
  assert.deepEqual(left, ['0', '1', '2'])

  for (const gate of gates) {
    gate.resolve()
  }
  await Promise.all(runs)
  assert.deepEqual(left, ['0', '1', '2', '3'])
})

test('a run cancelled while it still waits in the queue never leaves', async () => {
  const left: string[] = []
  const gates = [deferred(), deferred()]
  const request: ActionRequest = async (pluginId) => {
    await gates[Number(pluginId === 'b')].promise
    return { text: null, media: [] }
  }
  const run = (pluginId: string, signal = new AbortController().signal) =>
    enqueuePluginAction(pluginId, 'act', { arguments: {} }, signal, () => left.push(pluginId), request)

  const runs = [run('a'), run('b')]
  const signal = new AbortController()
  const cancelled = run('c', signal.signal)
  await turns()
  assert.deepEqual(left, ['a', 'b'])

  signal.abort()
  gates[0].resolve()
  gates[1].resolve()
  await assert.rejects(cancelled, { name: 'AbortError' })
  await Promise.all(runs)
  assert.deepEqual(left, ['a', 'b'])
})

test('a task that throws before returning a promise gives its slot back', async () => {
  const queue = new SlotQueue(1)

  await assert.rejects(
    queue.run(() => {
      throw new Error('sync boom')
    }),
    /sync boom/,
  )
  assert.equal(queue.free, 1)
  assert.equal(await queue.run(async () => 'next'), 'next')
})

test('a queued task that throws before returning a promise fails on its own', async () => {
  const queue = new SlotQueue(1)
  const gate = deferred()
  const first = queue.run(() => gate.promise)
  const second = queue.run(() => {
    throw new Error('queued boom')
  })

  gate.resolve()

  // The run that frees the slot is not blamed for the next one's throw.
  await first
  await assert.rejects(second, /queued boom/)
  assert.equal(queue.free, 1)
  assert.equal(await queue.run(async () => 'next'), 'next')
})

test('groupRoundMedia groups media and opaque plugin data by plugin id', () => {
  const grouped = groupRoundMedia(
    [
      { url: '/api/media/w/i/image-1.png', type: 'image/png', plugin: 'image' },
      { url: '/api/media/w/i/speech-1.wav', type: 'audio/wav', plugin: 'speech' },
      { url: '/api/media/w/i/image-2.png', type: 'image/png', plugin: 'image' },
    ],
    {
      speech: { segments: [{ file: 'speech-1.wav', speaker: '旁白' }] },
      notes: { summary: 'only metadata' },
    },
  )

  assert.deepEqual(grouped, [
    {
      plugin: 'image',
      media: [
        { url: '/api/media/w/i/image-1.png', type: 'image/png', plugin: 'image' },
        { url: '/api/media/w/i/image-2.png', type: 'image/png', plugin: 'image' },
      ],
      pluginData: undefined,
    },
    {
      plugin: 'speech',
      media: [{ url: '/api/media/w/i/speech-1.wav', type: 'audio/wav', plugin: 'speech' }],
      pluginData: { segments: [{ file: 'speech-1.wav', speaker: '旁白' }] },
    },
    {
      plugin: 'notes',
      media: [],
      pluginData: { summary: 'only metadata' },
    },
  ])
})

test('secret_keys marks a text field as secret and clearing a number sends null', () => {
  const fields = [
    { key: 'api_key', type: 'text' },
    { key: 'count', type: 'number' },
  ] as unknown as PluginField[]

  assert.equal(isSecretField(fields[0], ['api_key']), true)
  assert.equal(isSecretField(fields[1], ['api_key']), false)
  assert.deepEqual(
    settingsUpdate(fields, { api_key: '', count: 5 }, { api_key: '', count: null }, ['api_key']),
    { settings: { count: null } },
  )
  assert.deepEqual(
    settingsUpdate(fields, { api_key: '', count: 5 }, { api_key: 'sk-new', count: 5 }, ['api_key']),
    { settings: { api_key: 'sk-new' } },
  )
})
