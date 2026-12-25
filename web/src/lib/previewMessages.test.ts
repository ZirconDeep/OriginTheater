import assert from 'node:assert/strict'
import { test } from 'node:test'

import { previewMessageBody, previewMessageLabel } from './previewMessages.ts'

test('an assistant tool-call step with null content renders its calls and pretty arguments', () => {
  const message = {
    role: 'assistant',
    content: null,
    tool_calls: [
      {
        id: 'call_1',
        type: 'function',
        function: { name: 'read', arguments: '{"path":"characters/a.md","max_chars":8000}' },
      },
    ],
  }
  const body = previewMessageBody(message)
  assert.match(body, /工具调用 read/)
  assert.match(body, /call_1/)
  assert.match(body, /"path": "characters\/a\.md"/)
  assert.match(body, /"max_chars": 8000/)
  assert.doesNotMatch(body, /空内容/)
  assert.equal(previewMessageLabel(message, 0), '#1 助手消息 · 1 个工具调用')
})

test('assistant text and multiple tool calls are both shown', () => {
  const message = {
    role: 'assistant',
    content: '我先读一下设定。',
    tool_calls: [
      { id: 'a', function: { name: 'read', arguments: '{"path":"a.md"}' } },
      { id: 'b', function: { name: 'list', arguments: '{}' } },
    ],
  }
  const body = previewMessageBody(message)
  assert.match(body, /^我先读一下设定。/)
  assert.match(body, /工具调用 read/)
  assert.match(body, /工具调用 list/)
  assert.equal(previewMessageLabel(message, 2), '#3 助手消息 · 2 个工具调用')
})

test('tool result content is shown with its call id in the label', () => {
  const message = { role: 'tool', tool_call_id: 'call_1', content: '# 角色\n名字：老板' }
  assert.equal(previewMessageBody(message), '# 角色\n名字：老板')
  assert.equal(previewMessageLabel(message, 3), '#4 工具结果 · call_1')
})

test('plain user/system messages, empty assistant steps and empty arguments render', () => {
  assert.equal(previewMessageBody({ role: 'user', content: 'hello' }), 'hello')
  assert.equal(previewMessageBody({ role: 'assistant', content: null }), '（空内容）')
  assert.equal(previewMessageLabel({ role: 'user', content: 'x' }, 1), '#2 用户消息')
  assert.equal(previewMessageLabel({ role: 'system', content: 'x' }, 0), '#1 系统消息')

  const emptyArgs = previewMessageBody({
    role: 'assistant',
    content: null,
    tool_calls: [{ id: 'c', function: { name: 'list', arguments: '' } }],
  })
  assert.match(emptyArgs, /（无参数）/)
})
