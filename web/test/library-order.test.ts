// The library's three orders, on the TV and on a phone (docs/PLAN.md section 5.7).

import { describe, expect, it } from 'vitest'
import type { Song } from '../src/api'
import { sortLibrary } from '../src/library-order'

function song(title: string, artist: string, added_at?: string | null): Song {
  return {
    title,
    artist,
    origin: 'library',
    video_id: null,
    album: null,
    duration_s: 200,
    thumbnail_url: null,
    song_id: `${title}--${artist}`,
    lyrics: 'synced',
    added_at,
  }
}

function titles(songs: Song[]): string[] {
  return songs.map((each) => each.title)
}

describe('by title', () => {
  it('sorts A to Z, ignoring case and accents', () => {
    const songs = [song('Zeta', 'B'), song('ábaco', 'B'), song('Beta', 'B'), song('Acorde', 'B')]
    expect(titles(sortLibrary(songs, 'title'))).toEqual(['ábaco', 'Acorde', 'Beta', 'Zeta'])
  })

  it('breaks a tie by artist, titles apart only by case and accents tying', () => {
    const songs = [song('CANCAO', 'Zé Artist'), song('Canção', 'Ana Artist')]
    expect(sortLibrary(songs, 'title').map((each) => each.artist)).toEqual([
      'Ana Artist',
      'Zé Artist',
    ])
  })

  it('puts numbers in natural order', () => {
    const songs = [song('10 Coisas', 'A'), song('2 Coisas', 'A'), song('1 Coisa', 'A')]
    expect(titles(sortLibrary(songs, 'title'))).toEqual(['1 Coisa', '2 Coisas', '10 Coisas'])
  })
})

describe('by artist', () => {
  it('sorts A to Z, ignoring case and accents, ties by title', () => {
    const songs = [
      song('Second', 'elio artist'),
      song('Only', 'zeca Artist'),
      song('First', 'Élio Artist'),
      song('Any', 'Bruno Artist'),
    ]
    expect(titles(sortLibrary(songs, 'artist'))).toEqual(['Any', 'First', 'Second', 'Only'])
  })

  it('puts numbers in natural order', () => {
    const songs = [song('Ten', '10 Artist'), song('Two', '2 Artist')]
    expect(titles(sortLibrary(songs, 'artist'))).toEqual(['Two', 'Ten'])
  })
})

describe('by date added', () => {
  it('puts the newest first, ties by title, not by artist', () => {
    const songs = [
      song('Older', 'A', '2026-11-28T20:00:00Z'),
      song('Tied B', 'Ana Artist', '2026-11-29T10:00:00Z'),
      song('Newest', 'A', '2026-12-04T22:15:00Z'),
      song('tied a', 'Zé Artist', '2026-11-29T10:00:00Z'),
    ]
    expect(titles(sortLibrary(songs, 'recent'))).toEqual(['Newest', 'tied a', 'Tied B', 'Older'])
  })

  it('puts the songs without a date last, by title, not by artist', () => {
    const songs = [
      song('Zulu', 'Ana Artist', null),
      song('Dated', 'A', '2026-11-28T20:00:00Z'),
      song('Alfa', 'Zé Artist'),
    ]
    expect(titles(sortLibrary(songs, 'recent'))).toEqual(['Dated', 'Alfa', 'Zulu'])
  })

  it('takes a date it cannot read as no date, among the undated by title', () => {
    const songs = [
      song('Broken', 'A', 'not a date'),
      song('Dated', 'A', '2026-11-28T20:00:00Z'),
      song('Alfa', 'A', null),
    ]
    expect(titles(sortLibrary(songs, 'recent'))).toEqual(['Dated', 'Alfa', 'Broken'])
  })
})

it('leaves the list it was given as it was', () => {
  const songs = [song('Zeta', 'A'), song('Alfa', 'A')]
  sortLibrary(songs, 'title')
  expect(titles(songs)).toEqual(['Zeta', 'Alfa'])
})
