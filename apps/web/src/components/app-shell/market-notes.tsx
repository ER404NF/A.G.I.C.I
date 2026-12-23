import { X } from 'lucide-react'
import { useState, type FormEvent, type JSX } from 'react'
import { Link } from 'react-router'
import { ROUTES } from '../../router/routes'
import { useAddNote, useDismissNote, useMarketNotes } from '../../services/sections.service'

// Short notes beside the watchlist: your own, or (later) the news agent's, each one citing the
// article it rests on. Hiding a note does not delete it.
export function MarketNotes(): JSX.Element | null {
  const notes = useMarketNotes()
  const add = useAddNote()
  const dismiss = useDismissNote()
  const [text, setText] = useState('')

  if (notes.isPending || notes.isError) return null

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    await add
      .mutateAsync(text)
      .then(() => setText(''))
      .catch(() => undefined)
  }

  return (
    <section aria-label="Market notes" className="mx-2 mb-3 flex flex-col gap-2">
      <h3 className="px-2 py-1 text-xs font-semibold uppercase tracking-wide text-tp-muted">
        Market notes
      </h3>
      {notes.data.length === 0 && <p className="px-2 text-xs text-tp-text-2">No notes yet.</p>}
      <ul className="flex flex-col gap-1">
        {notes.data.map((note) => (
          <li
            key={note.note_id}
            className="flex items-start gap-1 rounded-tp-md border border-tp-line px-2 py-1.5"
          >
            <p className="tp-wrap flex-1 text-xs text-tp-text">
              {note.text}
              {note.source === 'NEWS_AGENT' && <span className="text-tp-muted"> · news agent</span>}
              {note.news_id && (
                <>
                  {' '}
                  <Link to={ROUTES.news} className="text-tp-accent underline">
                    source
                  </Link>
                </>
              )}
            </p>
            <button
              type="button"
              aria-label="Hide note"
              disabled={dismiss.isPending}
              className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
              onClick={() => dismiss.mutate({ noteId: note.note_id, dismissed: true })}
            >
              <X aria-hidden="true" className="h-3 w-3" />
            </button>
          </li>
        ))}
      </ul>
      <form onSubmit={(e) => void submit(e)} className="flex gap-1">
        <input
          aria-label="New market note"
          placeholder="Add a note"
          value={text}
          maxLength={2000}
          onChange={(e) => setText(e.target.value)}
          className="min-h-9 min-w-0 flex-1 rounded-tp-md border border-tp-line-strong bg-tp-panel px-2 text-xs text-tp-text"
        />
        <button
          type="submit"
          disabled={!text.trim() || add.isPending}
          className="tp-target rounded-tp-md border border-tp-line-strong px-2 text-xs font-semibold text-tp-text disabled:opacity-50"
        >
          Add
        </button>
      </form>
    </section>
  )
}
