import type { ChangeSetPayload, DirectorEvent } from '../api/client'

export type RoundGroup = {
  round: number | null
  items: DirectorEvent[]
  includePending: boolean
}

export type DirectorThreadModel = {
  groups: RoundGroup[]
  latestRound: number | null
  latestInteractionNo: number | null
  headerLabel: string
}

export function buildDirectorThreadModel(
  items: DirectorEvent[],
  pending: ChangeSetPayload | null,
): DirectorThreadModel {
  const groups = new Map<string, RoundGroup>()
  const order: string[] = []
  const of = (round: number | null | undefined): RoundGroup => {
    const key = round === null || round === undefined ? 'none' : String(round)
    let group = groups.get(key)
    if (!group) {
      group = { round: round ?? null, items: [], includePending: false }
      groups.set(key, group)
      order.push(key)
    }
    return group
  }
  for (const item of items) {
    of(item.round).items.push(item)
  }
  if (
    pending !== null &&
    !items.some(
      (item) => item.event === 'change_set' && item.change_set_id === pending.change_set_id,
    )
  ) {
    of(pending.round).includePending = true
  }
  const ordered = order
    .map((key) => groups.get(key) as RoundGroup)
    .sort((a, b) => (a.round ?? Number.MAX_SAFE_INTEGER) - (b.round ?? Number.MAX_SAFE_INTEGER))

  const threadRounds = items
    .map((item) => item.round)
    .filter((number): number is number => typeof number === 'number')
  if (pending !== null) {
    threadRounds.push(pending.round)
  }
  const latestRound = threadRounds.length > 0 ? Math.max(...threadRounds) : null
  const latestItems =
    latestRound === null ? [] : items.filter((item) => item.round === latestRound)
  const latestInteractionItems = latestItems.filter((item) => item.event !== 'manual_edit')
  const latestInteractionId =
    pending !== null && pending.round === latestRound
      ? pending.interaction_id
      : (latestInteractionItems.at(-1)?.interaction_id ?? null)
  const latestInteractionNo =
    latestInteractionItems.find(
      (item) =>
        item.interaction_id === latestInteractionId && typeof item.interaction_no === 'number',
    )?.interaction_no ??
    (pending !== null && pending.interaction_id === latestInteractionId
      ? pending.interaction_no ?? null
      : null)
  const headerLabel =
    latestRound === null
      ? ''
      : latestInteractionNo === null
        ? `第${latestRound}轮`
        : `第${latestRound}轮 · 第${latestInteractionNo}次交互`
  return { groups: ordered, latestRound, latestInteractionNo, headerLabel }
}
