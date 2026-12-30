export type UnifiedDiffKind = 'meta' | 'hunk' | 'add' | 'del' | 'ctx'

export type UnifiedDiffLine = {
  kind: UnifiedDiffKind
  text: string
}

/**
 * Classify unified diff lines for rendering.
 *
 * File header lines (`--- ` / `+++ `) are classified as `meta` only before the
 * first hunk header (`@@`), so deleted `-- ` or added `++ ` lines inside a
 * hunk stay classified as `del` / `add`.
 */
export function parseUnifiedDiff(diff: string): UnifiedDiffLine[] {
  if (!diff) {
    return []
  }
  const normalized = diff.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
  let inHunk = false
  return normalized.split('\n').map((line) => {
    if (line.startsWith('@@')) {
      inHunk = true
      return { kind: 'hunk', text: line }
    }
    if (!inHunk && (line.startsWith('--- ') || line.startsWith('+++ '))) {
      return { kind: 'meta', text: line }
    }
    if (line.startsWith('+')) {
      return { kind: 'add', text: line }
    }
    if (line.startsWith('-')) {
      return { kind: 'del', text: line }
    }
    return { kind: 'ctx', text: line }
  })
}
