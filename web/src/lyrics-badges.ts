// The TV's lyrics badges of search results not in the library (docs/PLAN.md
// section 5.8, Lyrics checker).

import { api, type BadgeStatus, type Song } from './api'

// The longest a result's add waits for its badge, from the search's answer:
// CEILING_S in packages/stage/src/stage/lyrics_check.py, the Stage's own.
export const BADGES_WITHIN_MS = 10_000

/**
 * One badge call at a time, in the order of the results: the Stage looks them
 * up one at a time anyway, and the browser's few connections to it stay free
 * for the state polls. All of them share BADGES_WITHIN_MS from now, so no add
 * waits longer; past it a badge is unknown without asking. The deadline runs
 * on performance.now(), which a change of the PC's clock does not move.
 */
export function lyricsOneByOne(songs: Song[], signal: AbortSignal): Promise<BadgeStatus>[] {
  const deadline = performance.now() + BADGES_WITHIN_MS
  let previous: Promise<unknown> = Promise.resolve()
  return songs.map((song) => {
    const status = previous
      .then(async (): Promise<BadgeStatus> => {
        const leftMs = deadline - performance.now()
        if (signal.aborted || leftMs <= 0) return 'unknown'
        return (await api.lyricsStatus(song, leftMs / 1000, signal)).status
      })
      .catch((): BadgeStatus => 'unknown')
    previous = status
    return status
  })
}
