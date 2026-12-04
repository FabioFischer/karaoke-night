// The library's orders, shared by the TV and the phone (docs/PLAN.md section 5.7).

import type { Song } from './api'

export type LibraryOrder = 'title' | 'artist' | 'recent'

// Case and accents ignored, as the search ignores them; numbers in natural
// order, so "2 Songs" comes before "10 Songs".
const collator = new Intl.Collator('pt-BR', { sensitivity: 'base', numeric: true })

function byTitle(a: Song, b: Song): number {
  return collator.compare(a.title, b.title) || collator.compare(a.artist, b.artist)
}

function byArtist(a: Song, b: Song): number {
  return collator.compare(a.artist, b.artist) || collator.compare(a.title, b.title)
}

/** Milliseconds since the epoch, or null for a song without a date (from an older Stage). */
function addedMs(song: Song): number | null {
  const ms = song.added_at ? Date.parse(song.added_at) : NaN
  return Number.isNaN(ms) ? null : ms
}

/** Newest first, ties by title; a song without a date goes after every dated one. */
function byRecent(a: Song, b: Song): number {
  const msA = addedMs(a)
  const msB = addedMs(b)
  if (msA !== msB) {
    if (msA === null) return 1
    if (msB === null) return -1
    return msB - msA
  }
  return byTitle(a, b)
}

const COMPARE: Record<LibraryOrder, (a: Song, b: Song) => number> = {
  title: byTitle,
  artist: byArtist,
  recent: byRecent,
}

/** A sorted copy of songs; songs equal in every key keep the order the Stage gave. */
export function sortLibrary(songs: Song[], order: LibraryOrder): Song[] {
  return [...songs].sort(COMPARE[order])
}
