import { useState } from 'react'
import type { BadgeStatus, Song } from '../api'
import { useAction, useCalls } from '../calls'
import { formatTime } from '../session'
import { text } from '../text'
import { ErrorNote } from './ErrorNote'

/**
 * A search or library result with its add button, which waits for the
 * result's lyrics badge: a song without lyrics can be swapped before it is added.
 */
export function SongItem({ song, lyrics }: { song: Song; lyrics: BadgeStatus | 'pending' }) {
  const calls = useCalls()
  const add = useAction()
  const [added, setAdded] = useState(false)

  async function addToPlaylist() {
    if (await add.run(() => calls.add(song))) setAdded(true)
  }

  const details = [song.artist, song.album, formatTime(song.duration_s)].filter(Boolean)
  return (
    <li className="song-item">
      {song.thumbnail_url ? (
        <img className="thumbnail" src={song.thumbnail_url} alt="" loading="lazy" />
      ) : (
        <div className="thumbnail thumbnail-empty" aria-hidden="true">
          {text.finder.noThumbnail}
        </div>
      )}
      <div className="song-item-text">
        <strong>
          {song.title}
          <LyricsBadge status={lyrics} />
        </strong>
        <span>{details.join(text.finder.separator)}</span>
        {song.song_id && <span className="ready-mark">{text.finder.ready}</span>}
      </div>
      <button
        type="button"
        disabled={add.busy || added || lyrics === 'pending'}
        onClick={addToPlaylist}
      >
        {add.busy ? text.finder.adding : added ? text.finder.added : text.finder.add}
      </button>
      {add.error && <ErrorNote code={add.error.code} detail={add.error.detail} />}
    </li>
  )
}

/** A small red mark for no lyrics or plain lyrics only, told apart by its name alone. */
function LyricsBadge({ status }: { status: BadgeStatus | 'pending' }) {
  const label =
    status === 'none' ? text.finder.lyricsNone : status === 'plain' ? text.finder.lyricsPlain : null
  if (label === null) return null
  return (
    <svg className="lyrics-badge" role="img" aria-label={label} viewBox="0 0 16 16">
      <title>{label}</title>
      <path d="M3 4.5h10M3 8h10M3 11.5h6M2 14 14 2" />
    </svg>
  )
}
