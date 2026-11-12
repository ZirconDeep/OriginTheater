/** Format an ISO timestamp for compact zh-CN display, falling back to the raw string. */
export function formatTime(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    return value
  }
  return date.toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })
}
