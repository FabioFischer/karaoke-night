import { Navigate } from 'react-router'
import type { StageState } from '../api'
import { PlayingView } from '../components/PlayingView'
import { SetupView } from '../components/SetupView'
import { currentEntry } from '../session'
import { text } from '../text'

/** /karaoke/stage: the setup, then the song playing. The results have their own route. */
export function StageScreen({ state }: { state: StageState }) {
  if (state.session.state === 'playing') return <PlayingView state={state} />
  if (state.session.state === 'setup') {
    if (state.playlist.length === 0) return <Navigate to="/karaoke" replace />
    // The Stage reads the session and the playlist apart, so a skip or a
    // removal in between leaves an answer whose song is not in its playlist.
    const entry = currentEntry(state)
    if (entry === null) return <p className="loading">{text.loading}</p>
    // Keyed by the entry, so the errors of a song never show on the next one.
    return <SetupView key={entry.id} state={state} entry={entry} />
  }
  return <p className="loading">{text.loading}</p>
}
