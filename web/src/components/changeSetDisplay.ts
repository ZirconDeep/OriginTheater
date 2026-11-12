import type { ChangeSetFilePayload } from '../api/client'

const OP_LABELS: Record<string, string> = {
  create: '新建',
  update: '整写',
  edit: '局部修改',
  delete: '删除',
}

export function changeSetLabel(changeKind: string | null | undefined): string {
  if (changeKind === 'world') return '世界更新'
  if (changeKind === 'narrative') return '剧情推进'
  return '变更集'
}

export function opLabel(op: string | null | undefined): string {
  return op ? (OP_LABELS[op] ?? op) : '修改'
}

export function isConceptPath(path: string): boolean {
  return (
    path.toLowerCase().endsWith('.md') &&
    path !== 'index.md' &&
    !path.endsWith('/index.md') &&
    !path.startsWith('plot/')
  )
}

export function displayedFileContent(file: ChangeSetFilePayload): string {
  return file.op === 'delete' ? (file.before ?? '') : file.after
}
