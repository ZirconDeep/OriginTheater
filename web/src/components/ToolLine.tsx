import type { DirectorEvent } from '../api/client'
import { toolLineLabel, toolLineSummary } from '../lib/toolTrail'

type ToolLineProps = {
  call: DirectorEvent
  result: DirectorEvent | undefined
}

/** One folded tool line: what was called, and how it went. */
export function ToolLine({ call, result }: ToolLineProps) {
  const tool = call.tool
  const ok = (result?.tool?.ok ?? true) !== false
  const content = result?.tool?.content ?? call.tool?.content ?? null
  const label = toolLineLabel(tool?.name, tool?.path, tool?.summary)
  const summary = toolLineSummary(label, result?.tool?.summary ?? null)
  const className = ok ? 'tool-line' : 'tool-line failed'
  const header = (
    <>
      <code>{label}</code>
      {summary && <span className="meta"> {summary}</span>}
    </>
  )
  if (!content) {
    return <div className={className}>{header}</div>
  }
  return (
    <details className={className}>
      <summary>{header}</summary>
      <pre className="narrative">{content}</pre>
    </details>
  )
}
