const INVALID_BRANCH_CHARS = new Set(' ~^:?*[\\<>:"|'.split(''))
const WINDOWS_RESERVED = new Set([
  'CON',
  'PRN',
  'AUX',
  'NUL',
  ...Array.from({ length: 9 }, (_, index) => `COM${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `LPT${index + 1}`),
])

/** The same Git-ref subset the backend validates (`git.line_name_error`). */
export function validateLineName(name: string): string | null {
  if (name.length === 0 || name.length > 64) {
    return '线路名需为 1–64 个字符'
  }
  if (name !== name.trim()) {
    return '线路名首尾不能有空白'
  }
  if ('-./'.includes(name[0] ?? '')) {
    return '线路名不能以 -、. 或 / 开头'
  }
  if (name.endsWith('/') || name.endsWith('.') || name.endsWith('.lock')) {
    return '线路名的结尾不合法'
  }
  if (name.includes('..') || name.includes('@{') || name.includes('//')) {
    return '线路名不能包含 ..、@{ 或 //'
  }
  if (name === '@') {
    return '线路名不能是 @'
  }
  for (const part of name.split('/')) {
    if (part.startsWith('.') || part.endsWith('.lock')) {
      return '线路名包含不合法的组成部分'
    }
    if (WINDOWS_RESERVED.has(part.split('.', 1)[0].toUpperCase())) {
      return '线路名包含 Windows 保留设备名'
    }
  }
  for (const char of name) {
    const code = char.charCodeAt(0)
    if (INVALID_BRANCH_CHARS.has(char) || code < 32 || code === 127) {
      return '线路名包含不合法字符'
    }
  }
  return null
}
