// The TV's lyrics badges (src/lyrics-badges.ts): one request at a time, all
// within 10 s of the search's answer, with a stubbed fetch and fake timers.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Song } from '../src/api'
import { lyricsOneByOne } from '../src/lyrics-badges'

function song(title: string): Song {
  return {
    title,
    artist: 'Placeholder Artist',
    origin: 'ytmusic',
    video_id: null,
    album: null,
    duration_s: 200,
    thumbnail_url: null,
    song_id: null,
  }
}

const SONGS = [song('First Song'), song('Second Song'), song('Third Song')]

/** Settles a promise into a value that can be checked while fake timers run. */
function settle<T>(promise: Promise<T>) {
  const outcome: { value?: T; done: boolean } = { done: false }
  promise.then((value) => Object.assign(outcome, { value, done: true }))
  return outcome
}

/**
 * A Stage that answers each badge after `answerMs(within_s)`, or gives up
 * with the call when it is aborted. Records the within_s of each request.
 */
function stubStage(answerMs: (withinS: number) => number, status = 'synced') {
  const asked: number[] = []
  vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
    const withinS = Number(new URL(url, 'http://stage.test').searchParams.get('within_s'))
    asked.push(withinS)
    return new Promise((resolve, reject) => {
      const timer = setTimeout(
        () => resolve(new Response(JSON.stringify({ status }), { status: 200 })),
        answerMs(withinS),
      )
      init?.signal?.addEventListener('abort', () => {
        clearTimeout(timer)
        reject(init.signal?.reason)
      })
    })
  })
  return asked
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date', 'performance'] })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the TV lyrics badges', () => {
  it('ends every badge 10 s after the search, asking nothing past it', async () => {
    const asked = stubStage((withinS) => withinS * 1000, 'unknown')
    const outcomes = lyricsOneByOne(SONGS, new AbortController().signal).map(settle)

    await vi.advanceTimersByTimeAsync(9_999)
    expect(outcomes.some((outcome) => outcome.done)).toBe(false)
    await vi.advanceTimersByTimeAsync(1)

    expect(outcomes.map((outcome) => outcome.value)).toEqual(['unknown', 'unknown', 'unknown'])
    expect(asked).toEqual([10])
  })

  it('sends each badge what is left of the 10 s', async () => {
    const asked = stubStage(() => 1_000)
    const outcomes = lyricsOneByOne(SONGS, new AbortController().signal).map(settle)

    await vi.advanceTimersByTimeAsync(3_000)

    expect(outcomes.map((outcome) => outcome.value)).toEqual(['synced', 'synced', 'synced'])
    expect(asked).toEqual([10, 9, 8])
  })

  it('leaves every badge unknown once the search is given up', async () => {
    const asked = stubStage(() => 60_000)
    const search = new AbortController()
    const outcomes = lyricsOneByOne(SONGS, search.signal).map(settle)
    await vi.advanceTimersByTimeAsync(1_000)

    search.abort()
    await vi.advanceTimersByTimeAsync(0)

    expect(outcomes.map((outcome) => outcome.value)).toEqual(['unknown', 'unknown', 'unknown'])
    expect(asked).toEqual([10])
  })
})
