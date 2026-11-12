const KIND_LABELS: Record<string, string> = {
  continue: '继续推进',
}

type Props = {
  channel: string | null | undefined
  kind: string | null | undefined
  text: string | null | undefined
}

/**
 * One user event, displayed verbatim unless it is a non-text action such as
 * ``continue``. There is deliberately no synthetic "导演指令：" prefix: the
 * director message may already contain that phrase, and adding one duplicates
 * the user's own text.
 */
export function UserInputNote({ channel, kind, text }: Props) {
  const value = typeof text === 'string' ? text : ''
  if (channel === 'director' || kind === 'player_action' || kind === 'message') {
    return value ? <p className="trigger-note">{value}</p> : null
  }
  if (!kind) {
    return value ? <p className="trigger-note">{value}</p> : null
  }
  return (
    <p className="trigger-note">
      {KIND_LABELS[kind] ?? kind}
      {value ? `：${value}` : ''}
    </p>
  )
}
