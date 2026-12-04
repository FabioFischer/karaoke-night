import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react'
import { toApiError, type ApiError, type BadgeStatus, type SearchAnswer, type Song } from '../api'
import { useCalls } from '../calls'
import { sortLibrary, type LibraryOrder } from '../library-order'
import { text } from '../text'
import { ErrorNote } from './ErrorNote'
import { SongItem } from './SongItem'

type Tab = 'search' | 'library'
/** A result's lyrics badge, pending until the Stage answers. */
type Badge = BadgeStatus | 'pending'

const ORDERS: { order: LibraryOrder; label: string }[] = [
  { order: 'title', label: text.finder.orderTitle },
  { order: 'artist', label: text.finder.orderArtist },
  { order: 'recent', label: text.finder.orderRecent },
]

type HeldOrder = [LibraryOrder, (order: LibraryOrder) => void]

const LibraryOrderContext = createContext<HeldOrder | null>(null)

/**
 * The TV's library order, held above the routes: the end of a song moves to
 * the results and unmounts the home screen, and the order must outlive it
 * until the page reloads. Never saved.
 */
export function LibraryOrderProvider({ children }: { children: ReactNode }) {
  const held = useState<LibraryOrder>('title')
  return <LibraryOrderContext.Provider value={held}>{children}</LibraryOrderContext.Provider>
}

function useLibraryOrder(): HeldOrder {
  const value = useContext(LibraryOrderContext)
  if (value === null) throw new Error('useLibraryOrder outside LibraryOrderProvider')
  return value
}

/** Search (library first, then YouTube Music) and the library, each song with its add button. */
export function SongFinder() {
  const [tab, setTab] = useState<Tab>('search')
  const [order, setOrder] = useLibraryOrder()
  return (
    <section className="finder">
      <div className="tabs" role="tablist">
        <TabButton active={tab === 'search'} onClick={() => setTab('search')}>
          {text.finder.searchTab}
        </TabButton>
        <TabButton active={tab === 'library'} onClick={() => setTab('library')}>
          {text.finder.libraryTab}
        </TabButton>
      </div>
      {/* The search stays mounted to keep its results; the library reloads each time it opens. */}
      <div hidden={tab !== 'search'}>
        <SearchView />
      </div>
      {tab === 'library' && <LibraryView order={order} onOrder={setOrder} />}
    </section>
  )
}

function TabButton(props: { active: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={props.active}
      className={props.active ? 'tab tab-active' : 'tab'}
      onClick={props.onClick}
    >
      {props.children}
    </button>
  )
}

export function SearchView() {
  const calls = useCalls()
  const [query, setQuery] = useState('')
  const [answer, setAnswer] = useState<SearchAnswer | null>(null)
  const [badges, setBadges] = useState<Badge[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  // The badges of the results shown; a new answer gives up on the last ones.
  const lookups = useRef<AbortController | null>(null)

  useEffect(() => () => lookups.current?.abort(), [])

  /** The results show at once; the badge of each one not in the library follows. */
  function askBadges(results: Song[]) {
    lookups.current?.abort()
    const controller = new AbortController()
    lookups.current = controller
    setBadges(results.map((song) => (song.song_id === null ? 'pending' : libraryBadge(song))))
    const asked = results.flatMap((song, index) => (song.song_id === null ? [index] : []))
    if (asked.length === 0) return
    const statuses = calls.lyricsStatuses(
      asked.map((index) => results[index]),
      controller.signal,
    )
    statuses.forEach((status, at) =>
      status.then((badge) => {
        if (controller.signal.aborted) return
        setBadges((shown) => shown.map((old, index) => (index === asked[at] ? badge : old)))
      }),
    )
  }

  async function search(event: FormEvent) {
    event.preventDefault()
    if (!query.trim()) return
    setBusy(true)
    setError(null)
    try {
      const found = await calls.search(query)
      setAnswer(found)
      askBadges(found.results)
    } catch (caught) {
      setError(toApiError(caught))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <form className="search-form" onSubmit={search}>
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={text.finder.searchPlaceholder}
          autoFocus
        />
        <button type="submit" disabled={busy}>
          {busy ? text.finder.searching : text.finder.searchButton}
        </button>
      </form>
      {error && <ErrorNote code={error.code} detail={error.detail} />}
      {answer?.notice === 'offline' && (
        <div className="note note-warning">
          <p>{text.finder.offlineNotice}</p>
          {answer.detail && <p className="detail">{answer.detail}</p>}
        </div>
      )}
      {answer && (
        <SongList songs={answer.results} badges={badges} empty={text.finder.noResults} />
      )}
    </>
  )
}

export function LibraryView(props: {
  order: LibraryOrder
  onOrder: (order: LibraryOrder) => void
}) {
  const calls = useCalls()
  const [songs, setSongs] = useState<Song[] | null>(null)
  const [error, setError] = useState<ApiError | null>(null)

  useEffect(() => {
    let cancelled = false
    calls
      .library()
      .then((answer) => !cancelled && setSongs(answer.songs))
      .catch((caught) => !cancelled && setError(toApiError(caught)))
    return () => {
      cancelled = true
    }
  }, [])

  if (error) return <ErrorNote code={error.code} detail={error.detail} />
  if (songs === null) return <p>{text.loading}</p>
  const sorted = sortLibrary(songs, props.order)
  return (
    <div className="library">
      {songs.length > 0 && (
        <div className="library-orders">
          {ORDERS.map(({ order, label }) => (
            <button
              key={order}
              type="button"
              aria-pressed={props.order === order}
              onClick={() => props.onOrder(order)}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      <SongList songs={sorted} badges={sorted.map(libraryBadge)} empty={text.finder.emptyLibrary} />
    </div>
  )
}

/** A library song's badge: from its manifest, so its add never waits. */
function libraryBadge(song: Song): BadgeStatus {
  return song.lyrics ?? 'unknown'
}

function SongList(props: { songs: Song[]; badges: Badge[]; empty: string }) {
  if (props.songs.length === 0) return <p className="muted">{props.empty}</p>
  return (
    <ul className="song-list">
      {props.songs.map((song, index) => (
        <SongItem
          key={song.song_id ?? song.video_id ?? String(index)}
          song={song}
          lyrics={props.badges[index] ?? 'unknown'}
        />
      ))}
    </ul>
  )
}
