// The count before the first sung line, on the TV and on a phone (docs/PLAN.md section 5.7).

import { describe, expect, it } from 'vitest'
import type { Lyrics } from '../src/api'
import { countdownStep } from '../src/session'

function synced(...lines: [number, string][]): Lyrics {
  return { status: 'synced', lines: lines.map(([time_s, text]) => ({ time_s, text })) }
}

describe('the count before the first sung line', () => {
  const lyrics = synced([10, 'Line one'], [12, 'Line two'])

  it('counts down from 4 to 1, one step a second, until the line starts', () => {
    expect(countdownStep(lyrics, 6)).toBe(4)
    expect(countdownStep(lyrics, 6.5)).toBe(4)
    expect(countdownStep(lyrics, 7)).toBe(3)
    expect(countdownStep(lyrics, 8)).toBe(2)
    expect(countdownStep(lyrics, 9)).toBe(1)
    expect(countdownStep(lyrics, 9.99)).toBe(1)
  })

  it('shows nothing before the count or from the line on', () => {
    expect(countdownStep(lyrics, 0)).toBeNull()
    expect(countdownStep(lyrics, 5.99)).toBeNull()
    expect(countdownStep(lyrics, 10)).toBeNull()
    expect(countdownStep(lyrics, 11)).toBeNull()
  })

  it('counts only before the first sung line, never before a later one', () => {
    const later = synced([10, 'Line one'], [30, 'Line two'])
    expect(countdownStep(later, 27)).toBeNull()
  })

  it('counts on negative positions, while the Stage holds a song sung at once', () => {
    const early = synced([1, 'Line one'])
    expect(countdownStep(early, -3)).toBe(4)
    expect(countdownStep(early, -2.5)).toBe(4)
    expect(countdownStep(early, 0)).toBe(1)
    expect(countdownStep(synced([0, 'Line one']), -4)).toBe(4)
  })

  it('skips a stamp without text, which is no sung line', () => {
    const blankFirst = synced([0, ''], [10, 'Line one'])
    expect(countdownStep(blankFirst, 7)).toBe(3)
    expect(countdownStep(synced([0, ''], [5, '']), 3)).toBeNull()
  })

  it('shows nothing without a position or without synced lyrics', () => {
    expect(countdownStep(lyrics, null)).toBeNull()
    expect(countdownStep({ status: 'unsynced', lines: [{ time_s: null, text: 'Line one' }] }, 0)).toBeNull()
    expect(countdownStep({ status: 'none', lines: [] }, 0)).toBeNull()
  })
})
