import { ArrowDown, ArrowUp, Pencil, Trash2, X } from 'lucide-react'
import { useState, type FormEvent, type JSX } from 'react'
import { Dialog } from 'radix-ui'
import { Link } from 'react-router'
import { Button } from '../../components/ui/button'
import { Input } from '../../components/ui/input'
import { useToast } from '../../components/ui/toast'
import { Z } from '../../lib/z-index'
import { instrumentPath } from '../../router/routes'
import { SectionsManager } from './sections-manager'
import {
  moved,
  mutationMessage,
  useArchiveWatchlist,
  useRemoveFromWatchlist,
  useRenameWatchlist,
  useReorderItems,
  type ListWithItems,
} from '../../services/watchlists.service'

const ICON_BUTTON =
  'tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface disabled:opacity-40'

// One watchlist: rename, reorder (its position and its items), remove items, archive.
// Every mutation carries the version it was rendered from, so a stale screen gets a
// clear conflict message instead of silently overwriting another change (M3.12.5).
export function ListSection({
  list,
  index,
  total,
  onMoveList,
}: {
  list: ListWithItems
  index: number
  total: number
  onMoveList: (delta: -1 | 1) => void
}): JSX.Element {
  const { summary, detail } = list
  const items = detail?.items ?? []
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(summary.name)
  const [message, setMessage] = useState<string | null>(null)
  const rename = useRenameWatchlist()
  const archive = useArchiveWatchlist()
  const reorder = useReorderItems()
  const remove = useRemoveFromWatchlist()
  const toast = useToast()
  const headingId = `list-${summary.watchlist_id}`

  async function run(action: () => Promise<unknown>, done?: string): Promise<void> {
    setMessage(null)
    try {
      await action()
      if (done) toast.notify(done)
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  async function submitRename(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!name.trim()) return
    await run(async () => {
      await rename.mutateAsync({
        watchlistId: summary.watchlist_id,
        name,
        expectedVersion: summary.version,
      })
      setEditing(false)
    }, 'Watchlist renamed')
  }

  return (
    <section
      aria-labelledby={headingId}
      className="rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        {editing ? (
          <form
            onSubmit={(event) => void submitRename(event)}
            className="flex min-w-0 flex-1 flex-wrap items-center gap-2"
          >
            <label htmlFor={`rename-${summary.watchlist_id}`} className="sr-only">
              Rename {summary.name}
            </label>
            <Input
              id={`rename-${summary.watchlist_id}`}
              value={name}
              maxLength={100}
              autoFocus
              autoComplete="off"
              className="min-w-0 flex-1"
              onChange={(event) => setName(event.target.value)}
            />
            <Button type="submit" variant="primary" disabled={!name.trim() || rename.isPending}>
              Save
            </Button>
            <Button
              onClick={() => {
                setEditing(false)
                setName(summary.name)
              }}
            >
              Cancel
            </Button>
          </form>
        ) : (
          <div className="min-w-0">
            <h2 id={headingId} className="tp-wrap text-lg font-semibold text-tp-text">
              {summary.name}
            </h2>
            <p className="text-xs text-tp-muted">
              {summary.item_count} {summary.item_count === 1 ? 'instrument' : 'instruments'}
            </p>
          </div>
        )}

        {!editing && (
          <div className="flex items-center gap-1">
            <button
              type="button"
              aria-label={`Rename ${summary.name}`}
              className={ICON_BUTTON}
              onClick={() => setEditing(true)}
            >
              <Pencil aria-hidden="true" className="h-4 w-4" />
            </button>
            <button
              type="button"
              aria-label={`Move ${summary.name} up`}
              disabled={index === 0}
              className={ICON_BUTTON}
              onClick={() => onMoveList(-1)}
            >
              <ArrowUp aria-hidden="true" className="h-4 w-4" />
            </button>
            <button
              type="button"
              aria-label={`Move ${summary.name} down`}
              disabled={index === total - 1}
              className={ICON_BUTTON}
              onClick={() => onMoveList(1)}
            >
              <ArrowDown aria-hidden="true" className="h-4 w-4" />
            </button>
            <ArchiveButton
              name={summary.name}
              pending={archive.isPending}
              onConfirm={() =>
                run(() => archive.mutateAsync(summary.watchlist_id), `Archived ${summary.name}`)
              }
            />
          </div>
        )}
      </div>

      {message && (
        <p role="alert" className="mt-2 text-sm text-tp-danger">
          {message}
        </p>
      )}

      {items.length === 0 ? (
        <p className="mt-3 text-sm text-tp-text-2">
          Nothing saved here yet. Open an instrument and choose &ldquo;Save to watchlist&rdquo;.
        </p>
      ) : (
        <ul className="mt-3 flex flex-col">
          {items.map((item, itemIndex) => (
            <li
              key={item.watchlist_item_id}
              className="flex items-center gap-2 border-t border-tp-line py-1.5 first:border-t-0"
            >
              <Link
                to={instrumentPath(item.instrument_id)}
                className="tp-target flex min-w-0 flex-1 flex-col rounded-tp-md px-1 hover:bg-tp-surface"
              >
                <span className="tp-data text-sm font-semibold text-tp-text">{item.symbol}</span>
                <span className="tp-wrap text-xs text-tp-text-2">
                  {item.name}
                  {item.market_mic ? ` · ${item.market_mic}` : ''}
                  {item.lifecycle_status !== 'ACTIVE'
                    ? ` · ${item.lifecycle_status.toLowerCase()}`
                    : ''}
                </span>
              </Link>
              <button
                type="button"
                aria-label={`Move ${item.symbol} up in ${summary.name}`}
                disabled={itemIndex === 0 || reorder.isPending}
                className={ICON_BUTTON}
                onClick={() => {
                  const next = moved(items, itemIndex, -1)
                  if (next)
                    void run(() =>
                      reorder.mutateAsync({
                        watchlistId: summary.watchlist_id,
                        instrumentIds: next.map((i) => i.instrument_id),
                        expectedVersion: summary.version,
                      }),
                    )
                }}
              >
                <ArrowUp aria-hidden="true" className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label={`Move ${item.symbol} down in ${summary.name}`}
                disabled={itemIndex === items.length - 1 || reorder.isPending}
                className={ICON_BUTTON}
                onClick={() => {
                  const next = moved(items, itemIndex, 1)
                  if (next)
                    void run(() =>
                      reorder.mutateAsync({
                        watchlistId: summary.watchlist_id,
                        instrumentIds: next.map((i) => i.instrument_id),
                        expectedVersion: summary.version,
                      }),
                    )
                }}
              >
                <ArrowDown aria-hidden="true" className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label={`Remove ${item.symbol} from ${summary.name}`}
                disabled={remove.isPending}
                className={ICON_BUTTON}
                onClick={() =>
                  void run(
                    () =>
                      remove.mutateAsync({
                        watchlistId: summary.watchlist_id,
                        instrumentId: item.instrument_id,
                      }),
                    `Removed ${item.symbol}`,
                  )
                }
              >
                <X aria-hidden="true" className="h-4 w-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <SectionsManager
        watchlistId={summary.watchlist_id}
        name={summary.name}
        items={items.map((i) => ({ instrument_id: i.instrument_id, symbol: i.symbol }))}
      />
    </section>
  )
}

function ArchiveButton({
  name,
  pending,
  onConfirm,
}: {
  name: string
  pending: boolean
  onConfirm: () => Promise<void>
}): JSX.Element {
  const [open, setOpen] = useState(false)
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger
        aria-label={`Archive ${name}`}
        className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
      >
        <Trash2 aria-hidden="true" className="h-4 w-4" />
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          className="fixed left-1/2 top-1/2 flex w-[min(26rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 rounded-tp-lg border border-tp-line bg-tp-panel p-5 shadow-2xl"
        >
          <Dialog.Title className="tp-wrap text-lg font-semibold text-tp-text">
            Archive {name}?
          </Dialog.Title>
          <Dialog.Description className="text-sm text-tp-text-2">
            The watchlist is hidden, not deleted. Its instruments and your other watchlists are
            untouched, and the name becomes free to reuse.
          </Dialog.Description>
          <div className="flex justify-end gap-2">
            <Dialog.Close asChild>
              <Button>Cancel</Button>
            </Dialog.Close>
            <Button
              variant="primary"
              disabled={pending}
              onClick={() => {
                void onConfirm().then(() => setOpen(false))
              }}
            >
              Archive
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
