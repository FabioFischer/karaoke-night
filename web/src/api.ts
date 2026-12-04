// The Stage API of docs/PLAN.md section 5.8, as the screens use it.

export type Origin = 'library' | 'ytmusic' | 'yt-dlp'

/** Whether a song has lyrics: synced, plain only, or none. */
export type LyricsStatus = 'synced' | 'plain' | 'none'

/** A result's lyrics as its badge shows them: unknown when LRCLIB did not tell in time. */
export type BadgeStatus = LyricsStatus | 'unknown'

export interface Song {
  title: string
  artist: string
  origin: Origin
  video_id: string | null
  album: string | null
  duration_s: number | null
  thumbnail_url: string | null
  song_id: string | null
  /** A library song's, from its manifest; null for a result not in the library, absent from an older Stage. */
  lyrics?: LyricsStatus | null
  /**
   * When a library song entered the library, as `YYYY-MM-DDTHH:MM:SSZ`; null
   * for a result not in the library, absent from an older Stage.
   */
  added_at?: string | null
}

export type EntryState =
  | 'queued'
  | 'starting'
  | 'downloading'
  | 'separating'
  | 'lyrics'
  | 'packaging'
  | 'fetching'
  | 'ready'
  | 'failed'

export interface Progress {
  files_done: number
  files_total: number
  bytes_done: number
}

export interface Entry {
  id: string
  state: EntryState
  step: string | null
  progress: Progress | null
  error: string | null
  detail: string | null
  song: Song
}

export type SessionState = 'setup' | 'playing' | 'results'

/** The music's and the voices' volumes in dB, for the whole night. */
export interface Volumes {
  music_db: number
  voice_db: number
}

export interface Session {
  state: SessionState
  entry_id: string | null
  muted: string[]
  key: number
  position_s: number | null
  duration_s: number | null
  error: string | null
  detail: string | null
  stems: string[]
  paused: boolean
  /** Null until the Stage read them from REAPER. */
  volumes: Volumes | null
  /** Only in setup: an excerpt of the song plays, and position_s follows it. */
  previewing: boolean
}

export interface StageState {
  session: Session
  playlist: Entry[]
}

export interface SearchAnswer {
  results: Song[]
  notice: 'offline' | null
  detail: string | null
}

export interface LyricsLine {
  time_s: number | null
  text: string
}

export interface Lyrics {
  status: 'synced' | 'unsynced' | 'none'
  lines: LyricsLine[]
}

export type SessionAction =
  | 'start'
  | 'stop'
  | 'pause'
  | 'resume'
  | 'play_next'
  | 'setup_next'
  | 'skip'
  | 'preview'
  | 'preview/stop'

/** One place up (-1) or down (1) in the playlist. */
export type MoveBy = -1 | 1

/** A refusal of the Stage: a stable code for the screen, an English detail. */
export class ApiError extends Error {
  code: string
  detail: string

  constructor(code: string, detail: string) {
    super(`${code}: ${detail}`)
    this.code = code
    this.detail = detail
  }
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error
  return new ApiError('network', error instanceof Error ? error.message : String(error))
}

/** One call to an API; `signal` lets a caller give up on it, which reads as `network`. */
export async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (error) {
    throw toApiError(error)
  }
  if (response.status === 204) return undefined as T
  const payload = await response.json().catch((error) => {
    // A body cut by the caller giving up is a failed call, not an empty answer.
    if (signal?.aborted) throw toApiError(error)
    return null
  })
  if (!response.ok) {
    if (payload && typeof payload.error === 'string') {
      throw new ApiError(payload.error, String(payload.detail ?? ''))
    }
    throw new ApiError('http_error', `${method} ${path}: HTTP ${response.status}`)
  }
  return payload as T
}

function lookupParams(song: Song): URLSearchParams {
  const params = new URLSearchParams({ title: song.title, artist: song.artist })
  if (song.album !== null) params.set('album', song.album)
  if (song.duration_s !== null) params.set('duration_s', String(song.duration_s))
  return params
}

export const api = {
  state: () => request<StageState>('GET', '/api/state'),
  search: (query: string) =>
    request<SearchAnswer>('GET', `/api/search?q=${encodeURIComponent(query)}`),
  library: () => request<{ songs: Song[] }>('GET', '/api/library'),
  /** Blocks on the Stage until LRCLIB answers, withinS at most and never past 10 s. */
  lyricsStatus: (song: Song, withinS: number, signal?: AbortSignal) =>
    request<{ status: BadgeStatus }>(
      'GET',
      `/api/lyrics/status?${lookupParams(song)}&within_s=${withinS}`,
      undefined,
      signal,
    ),
  lyrics: (songId: string) =>
    request<Lyrics>('GET', `/api/library/${encodeURIComponent(songId)}/lyrics`),
  add: (song: Song) => request<Entry>('POST', '/api/playlist', song),
  remove: (entryId: string) =>
    request<void>('DELETE', `/api/playlist/${encodeURIComponent(entryId)}`),
  move: (entryId: string, by: MoveBy) =>
    request<StageState>('POST', `/api/playlist/${encodeURIComponent(entryId)}/move`, { by }),
  settings: (muted: string[], key: number) =>
    request<StageState>('PUT', '/api/session/settings', { muted, key }),
  setVolumes: (volumes: Volumes) => request<StageState>('PUT', '/api/session/volumes', volumes),
  act: (action: SessionAction) => request<StageState>('POST', `/api/session/${action}`),
}
