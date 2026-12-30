import { parseUnifiedDiff } from '../lib/unifiedDiff'

type Props = {
  diff: string
}

export function UnifiedDiff({ diff }: Props) {
  const lines = parseUnifiedDiff(diff)
  if (lines.length === 0) {
    return <p className="meta">（无文本差异）</p>
  }
  return (
    <pre className="unified-diff">
      <span className="unified-diff-inner">
        {lines.map((line, index) => (
          <span key={index} className={`diff-line diff-${line.kind}`}>
            {line.text || ' '}
          </span>
        ))}
      </span>
    </pre>
  )
}
