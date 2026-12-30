/** One run sample, reduced to what the world poll compares. */
export type WorldPollSample = {
  rev: string
  /**
   * The idle manual-change signature, or null while the server withholds it
   * (generating, or an interaction is still open).
   */
  manualSig: string | null
}

/**
 * Whether a new run sample means the world's files may have changed.
 *
 * A withheld signature is not evidence of anything, so it is never compared: a
 * sample without one only counts when the revision moved. The first sample of
 * a world is only remembered.
 */
export function pollChanged(last: WorldPollSample | null, next: WorldPollSample): boolean {
  if (last === null) {
    return false
  }
  if (last.rev !== next.rev) {
    return true
  }
  return next.manualSig !== null && last.manualSig !== next.manualSig
}
