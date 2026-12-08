/**
 * Render smoke test: the plugin pages and the story round with sample data must
 * render on the server with the expected content. Run from web/ with:
 *   npm run smoke
 * (the walkthrough items of the test definition still need a real browser)
 */
import React from 'react'
import { renderToString } from 'react-dom/server'
import type { ComponentProps } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'

import { normalizePlugin, queryKeys, type components } from '../src/api/client.ts'
import { MediaStrip } from '../src/components/MediaStrip.tsx'
import { PluginButtonDisplay } from '../src/components/PluginActionButton.tsx'
import { StoryRound } from '../src/components/StoryRound.tsx'
import { ArgumentForm } from '../src/components/ArgumentForm.tsx'
import { reduceButton, type ButtonState } from '../src/lib/plugins.ts'
import { PluginsSettingsPage } from '../src/pages/PluginsSettingsPage.tsx'

type PluginListItem = components['schemas']['PluginListItem']

const plugin = (overrides: Partial<PluginListItem>): PluginListItem =>
  normalizePlugin({
    id: 'image',
    name: '图像',
    description: '生成插图',
    enabled: true,
    active: true,
    has_settings_component: false,
    fields: [
      { key: 'base_url', label: '地址', type: 'text', default: 'http://x' },
      { key: 'api_key', label: '密钥', type: 'secret' },
      { key: 'count', label: '张数', type: 'number', default: 1 },
      { key: 'cache', label: '缓存', type: 'switch', default: true },
      { key: 'style', label: '风格', type: 'select', options: ['写实', '水彩'], default: '写实' },
      { key: 'model', label: '模型', type: 'model', options: ['local', 'cloud'] },
    ],
    secret_keys: ['api_key'],
    required_settings: ['base_url'],
    settings: { base_url: 'http://x', api_key: '', api_key_hint: '1234', cache: true },
    buttons: [
      {
        action: 'make',
        label: '生成插图',
        placement: 'round',
        parameters: {
          type: 'object',
          properties: { seed: { type: 'string', title: '种子' }, slow: { type: 'boolean', title: '慢速' } },
          required: ['seed'],
        },
      },
      { action: 'refresh', label: '刷新', placement: 'settings' },
    ],
    tool_actions: [],
    exposed: [],
    ...overrides,
  } as PluginListItem)

const failures: string[] = []
function check(name: string, render: () => string, mustContain: string[] = [], mustNotContain: string[] = []) {
  try {
    const html = render()
    const missing = mustContain.filter((text) => !html.includes(text))
    const forbidden = mustNotContain.filter((text) => html.includes(text))
    if (missing.length > 0 || forbidden.length > 0) {
      failures.push(`${name}: missing ${JSON.stringify(missing)} / must not contain ${JSON.stringify(forbidden)}`)
    } else {
      console.log(`ok   ${name} (${html.length} chars)`)
    }
  } catch (error) {
    failures.push(`${name}: ${(error as Error).message}`)
  }
}

function withData(plugins: PluginListItem[], node: React.ReactElement) {
  const client = new QueryClient()
  client.setQueryData(queryKeys.plugins, { plugins: plugins.map(normalizePlugin) })
  return renderToString(
    <QueryClientProvider client={client}>
      <MemoryRouter>{node}</MemoryRouter>
    </QueryClientProvider>,
  )
}

const round = {
  number: 1,
  narrative: '正文',
  flow: [
    { part: 'narrative', node: 'a'.repeat(40), interaction_id: 'b'.repeat(32), media: [] },
  ],
}

check('story round with a round button and a media strip', () =>
  withData(
    [plugin({})],
    <StoryRound
      round={
        {
          ...round,
          flow: [
            {
              ...round.flow[0],
              media: [{ url: '/api/media/w/i/image-1.png', type: 'image/png', plugin: 'image' }],
            },
          ],
        } as never
      }
      worldId="w"
      historyNodeBySha={new Map()}
      currentTip={null}
      historyReason={null}
      rollbackPending={false}
      onRollback={() => {}}
      onReplayStarted={() => {}}
      plugins={[plugin({})]}
    />,
  ),
  // The button's argument form is there, closed.
  ['生成插图', '<img', '/api/media/w/i/image-1.png', 'aria-expanded="false"'],
)
check('story round written by hand shows no button', () =>
  withData(
    [plugin({})],
    <StoryRound
      round={{ ...round, flow: [{ part: 'narrative', node: null, interaction_id: null, media: [] }] } as never}
      worldId="w"
      historyNodeBySha={new Map()}
      currentTip={null}
      historyReason={null}
      rollbackPending={false}
      onRollback={() => {}}
      onReplayStarted={() => {}}
      plugins={[plugin({})]}
    />,
  ),
  ['正文'],
  ['生成插图', 'round-plugins'],
)
const broken = plugin({
  id: 'broken',
  name: '坏的',
  error: 'RuntimeError (host.py:1)',
  active: false,
  fields: [],
  buttons: [],
})
const withComponent = plugin({
  id: 'missing-component-demo',
  name: '未构建组件',
  has_settings_component: true,
  fields: [],
  buttons: [],
})
const switchedOff = plugin({
  id: 'off',
  name: '关着的',
  description: '开关关着',
  enabled: false,
  active: false,
  fields: [],
  buttons: [{ action: 'sync', label: '同步', placement: 'settings' }],
})
check('plugins settings page, a healthy plugin selected', () =>
  withData(
    [plugin({}), broken, withComponent],
    <PluginsSettingsPage />,
  ),
  [
    '图像',
    '生成插图',
    '运行中',
    '未运行',
    '重启后生效',
    '已保存 …1234',
    '写实',
    '刷新',
    // The shared button, at rest.
    'class="settings-mini"',
    'aria-busy="false"',
    '>刷新</button>',
  ],
  ['sk-', '加载失败', '需要重新构建前端'],
)
check('plugins settings page, a switched-off plugin selected: its button cannot be clicked', () =>
  withData(
    [switchedOff, plugin({})],
    <PluginsSettingsPage />,
  ),
  ['关着的', '已关闭', '同步', 'class="settings-mini"', 'disabled=""', '>同步</button>'],
)
check('plugins settings page, a plugin that failed to load selected', () =>
  withData(
    [broken, plugin({})],
    <PluginsSettingsPage />,
  ),
  ['加载失败', 'RuntimeError', '重启后生效'],
  ['保存设置'],
)
check('plugins settings page, a plugin whose component this build lacks selected', () =>
  withData(
    [withComponent, plugin({})],
    <PluginsSettingsPage />,
  ),
  ['需要重新构建前端', '这个插件没有可配置的设置'],
  [],
)

check('a required choice with no default shows an explicit empty option', () =>
  renderToString(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ArgumentForm
          schema={{ type: 'object', properties: { voice: { type: 'string', enum: ['甲', '乙'], title: '音色' } }, required: ['voice'] }}
          onCancel={() => {}}
          onSubmit={() => {}}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  ),
  ['<option value="" selected="">请选择…</option>', '音色 *'],  // the empty option is the one shown
)

// How a plugin button reads in each of its states. The state machine is the real
// one, so each waiting state is reached by the events that lead to it.
const button = (state: ButtonState, extra: Partial<ComponentProps<typeof PluginButtonDisplay>> = {}) =>
  renderToString(
    <PluginButtonDisplay
      label="生成插图"
      state={state}
      buttonClass="history-action"
      onMain={() => {}}
      onCancel={() => {}}
      {...extra}
    />,
  )
const CANCEL = '>取消</button>'
/** What only a button with a run going shows: it cannot be clicked, and it can be cancelled. */
const WAITING = ['disabled', 'aria-busy="true"', CANCEL]
const queued = reduceButton({ phase: 'idle' }, { type: 'queued' })
const running = reduceButton(queued, { type: 'start' })
const remote = reduceButton(running, { type: 'remote' })
/** The server refusing a cancel; it does so with a reason of its own. */
const refused = { type: 'cancelFailed', message: '插件拒绝了这次取消' } as const
const REFUSED = ['class="error"', 'role="alert"', '>取消失败：插件拒绝了这次取消</p>']

check('an idle button shows its label and can be clicked', () => button({ phase: 'idle' }), ['>生成插图</button>'], [
  ...WAITING,
  '排队中',
  'role=',
])
check(
  'a queued button says so, cannot be clicked, and can be cancelled',
  () => button(queued),
  ['>排队中…</button>', ...WAITING, 'aria-label="取消生成插图"'],
  ['生成插图…', '正在运行'],
)
check(
  'a running button shows its label with an ellipsis, cannot be clicked, and can be cancelled',
  () => button(running),
  ['>生成插图…</button>', ...WAITING],
  ['排队中', '正在运行', '取消失败'],
)
check(
  'a running button the server reported says where that run may come from',
  () => button(remote),
  ['>生成插图…</button>', ...WAITING, '正在运行（可能是刷新前或别的标签页启动的）'],
  ['排队中', '取消失败'],
)
check(
  'a running button whose cancel the server refused keeps running, and says why the cancel failed',
  () => button(reduceButton(running, refused)),
  ['>生成插图…</button>', ...WAITING, ...REFUSED],
  ['排队中'],
)
check(
  'a remote running button whose cancel the server refused stays that way, and says why',
  () => button(reduceButton(remote, refused)),
  ['>生成插图…</button>', ...WAITING, '正在运行（可能是刷新前或别的标签页启动的）', ...REFUSED],
  ['排队中'],
)
check(
  'a done button shows its line and can be clicked again',
  () => button(reduceButton(running, { type: 'succeeded', text: '好了' })),
  ['class="meta"', 'role="status"', '>好了</p>'],
  [...WAITING, 'role="alert"'],
)
check(
  'a done button without a line shows none',
  () => button({ phase: 'done', text: null }),
  ['>生成插图</button>'],
  [...WAITING, '<p'],
)
check(
  'a failed button shows the reason as an error and can be clicked again',
  () => button(reduceButton(running, { type: 'failed', message: '插件出错' })),
  ['class="error"', 'role="alert"', '>插件出错</p>'],
  [...WAITING],
)
check(
  'a cancelled run reads as a neutral status, not an error',
  () => button(reduceButton(queued, { type: 'cancelled' })),
  ['class="meta"', 'role="status"', '>操作已取消</p>'],
  ['role="alert"', ...WAITING],
)
check(
  'a button whose argument form is open says so',
  () =>
    button(
      { phase: 'idle' },
      {
        expanded: true,
        form: (
          <ArgumentForm
            schema={{ type: 'object', properties: { seed: { type: 'string', title: '种子' } } }}
            onCancel={() => {}}
            onSubmit={() => {}}
          />
        ),
      },
    ),
  ['aria-expanded="true"', 'argument-form', '种子'],
  // The form's own cancel button is expected here, so only the busy marks are forbidden.
  ['disabled', 'aria-busy="true"'],
)

check(
  'a registered round media renderer owns its media and opaque metadata while other plugins keep defaults',
  () =>
    renderToString(
      <MediaStrip
        worldId="w"
        interactionId="i"
        media={[
          { url: '/api/media/w/i/image-1.png', type: 'image/png', plugin: 'image' },
          { url: '/api/media/w/i/speech-1.wav', type: 'audio/wav', plugin: 'speech' },
        ]}
        pluginData={{ speech: { title: '朗读清单' } }}
        renderers={{
          speech: ({ worldId, interactionId, media, pluginData }) => (
            <div data-custom={`${worldId}:${interactionId}`}>
              {`${String(pluginData?.title ?? '')}:${media.length}`}
            </div>
          ),
        }}
      />,
    ),
  ['<img', '/api/media/w/i/image-1.png', 'data-custom="w:i"', '朗读清单:1'],
  ['<audio'],
)

check(
  'metadata alone without a registered renderer renders no empty media strip',
  () => renderToString(<MediaStrip media={[]} pluginData={{ speech: { title: '隐形' } }} />),
  [],
  ['round-media', '隐形'],
)

check(
  'a field declared secret only through secret_keys renders as a password input with hint',
  () => {
    const item = plugin({
      id: 'keyed',
      name: '密钥插件',
      fields: [{ key: 'api_key', label: '密钥', type: 'text' }],
      secret_keys: ['api_key'],
      settings: { api_key: '', api_key_hint: '9876' },
      buttons: [],
    })
    return withData([item], <PluginsSettingsPage />)
  },
  ['type="password"', '已保存 …9876'],
)

if (failures.length > 0) {
  console.log(failures.join('\n'))
  process.exit(1)
}
