/**
 * Preview message formatting matching the OpenAI-shaped messages produced by
 * `server.llm.client.assistant_message` and `server.engine.messages`.
 */

type ToolCall = {
  id: string
  function: { name: string; arguments: string }
}

export type PreviewMessage = {
  role?: string
  content?: string | null
  tool_calls?: ToolCall[]
  tool_call_id?: string
}

function formatArguments(raw: string): string {
  if (!raw.trim()) {
    return '（无参数）'
  }
  return JSON.stringify(JSON.parse(raw), null, 2)
}

function formatToolCalls(calls: ToolCall[] | undefined): string {
  if (!calls?.length) {
    return ''
  }
  return calls
    .map(
      (call) =>
        `→ 工具调用 ${call.function.name}（${call.id}）\n参数：\n${formatArguments(call.function.arguments)}`,
    )
    .join('\n\n')
}

/** The readable body of one preview message, including tool calls/results. */
export function previewMessageBody(message: PreviewMessage): string {
  const parts: string[] = []
  if (message.content) {
    parts.push(message.content)
  }
  const calls = formatToolCalls(message.tool_calls)
  if (calls) {
    parts.push(calls)
  }
  return parts.length > 0 ? parts.join('\n\n') : '（空内容）'
}

/** The `<summary>` label of one preview message. */
export function previewMessageLabel(message: PreviewMessage, index: number): string {
  const role = message.role
  const label =
    role === 'system'
      ? '系统消息'
      : role === 'user'
        ? '用户消息'
        : role === 'assistant'
          ? '助手消息'
          : role === 'tool'
            ? '工具结果'
            : role || '消息'
  if (role === 'tool' && message.tool_call_id) {
    return `#${index + 1} ${label} · ${message.tool_call_id}`
  }
  if (role === 'assistant' && message.tool_calls?.length) {
    return `#${index + 1} ${label} · ${message.tool_calls.length} 个工具调用`
  }
  return `#${index + 1} ${label}`
}
