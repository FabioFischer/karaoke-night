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
    // In the setup the song of the session is the first entry, so none means an empty playlist.
    const entry = currentEntry(state)
    if (entry === null) return <Navigate to="/karaoke" replace />
    // Keyed by the entry, so the errors of a song never show on the next one.
    return <SetupView key={entry.id} state={state} entry={entry} />
  }
  return <p className="loading">{text.loading}</p>
}
