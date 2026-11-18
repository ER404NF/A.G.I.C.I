import { BookmarkPlus, X } from 'lucide-react'
import { useState, type FormEvent, type JSX } from 'react'
import { Dialog } from 'radix-ui'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Spinner } from '../../components/ui/spinner'
import { useToast } from '../../components/ui/toast'
import { Z } from '../../lib/z-index'
import {
  mutationMessage,
  useAddToWatchlist,
  useCreateWatchlist,
  useMembership,
  useRemoveFromWatchlist,
} from '../../services/watchlists.service'

// M3.12: save an instrument to any number of the user's watchlists (the app puts no
// artificial cap on lists or items). The same instrument may sit in many lists; adding
// twice is a no-op. Items are added by instrument id, never by a typed ticker.
export function SaveToWatchlist({
  instrumentId,
  symbol,
}: {
  instrumentId: string
  symbol: string
}): JSX.Element {
  const [open, setOpen] = useState(false)
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger asChild>
        <Button variant="primary">
          <BookmarkPlus aria-hidden="true" className="h-5 w-5" />
          Save to watchlist
        </Button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 flex max-h-[85vh] w-[min(28rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-4 overflow-y-auto rounded-tp-lg border border-tp-line bg-tp-panel p-5 shadow-2xl"
        >
          <div className="flex items-start justify-between gap-3">
            <Dialog.Title className="tp-wrap text-lg font-semibold text-tp-text">
              Save {symbol} to a watchlist
            </Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="tp-target inline-flex shrink-0 items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
            >
              <X aria-hidden="true" className="h-5 w-5" />
            </Dialog.Close>
          </div>
          <SaveBody instrumentId={instrumentId} symbol={symbol} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}

function SaveBody({ instrumentId, symbol }: { instrumentId: string; symbol: string }): JSX.Element {
  const membership = useMembership(instrumentId)
  const add = useAddToWatchlist()
  const remove = useRemoveFromWatchlist()
  const create = useCreateWatchlist()
  const toast = useToast()
  const [name, setName] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  async function toggle(watchlistId: string, listName: string, present: boolean): Promise<void> {
    setMessage(null)
    setBusyId(watchlistId)
    try {
      if (present) await remove.mutateAsync({ watchlistId, instrumentId })
      else await add.mutateAsync({ watchlistId, instrumentId })
      toast.notify(
        present ? `Removed ${symbol} from ${listName}` : `Saved ${symbol} to ${listName}`,
      )
    } catch (error) {
      setMessage(mutationMessage(error))
    } finally {
      setBusyId(null)
    }
  }

  async function createAndAdd(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!name.trim()) return
    setMessage(null)
    try {
      const created = await create.mutateAsync(name)
      await add.mutateAsync({ watchlistId: created.watchlist_id, instrumentId })
      toast.notify(`Saved ${symbol} to ${created.name}`)
      setName('')
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  return (
    <>
      {membership.kind === 'loading' && (
        <p aria-busy="true" className="flex items-center gap-2 text-sm text-tp-text-2">
          <Spinner /> Loading your watchlists…
        </p>
      )}
      {membership.kind === 'error' && (
        <p role="alert" className="text-sm text-tp-text-2">
          Your watchlists are temporarily unavailable. Nothing was changed.
        </p>
      )}
      {membership.kind === 'ready' && membership.lists.length === 0 && (
        <p className="text-sm text-tp-text-2">
          You have no watchlists yet. Create one below to save {symbol}.
        </p>
      )}
      {membership.kind === 'ready' && membership.lists.length > 0 && (
        <ul aria-label="Your watchlists" className="flex flex-col gap-2">
          {membership.lists.map((list) => (
            <li
              key={list.watchlistId}
              className="flex items-center justify-between gap-3 rounded-tp-md border border-tp-line px-3 py-2"
            >
              <span className="min-w-0">
                <span className="tp-wrap block font-semibold text-tp-text">{list.name}</span>
                <span className="text-xs text-tp-muted">
                  {list.itemCount} {list.itemCount === 1 ? 'instrument' : 'instruments'}
                  {list.present ? ' · saved here' : ''}
                </span>
              </span>
              <Button
                variant={list.present ? 'secondary' : 'primary'}
                disabled={busyId !== null}
                aria-label={`${list.present ? 'Remove' : 'Add'} ${symbol} ${
                  list.present ? 'from' : 'to'
                } ${list.name}`}
                onClick={() => void toggle(list.watchlistId, list.name, list.present)}
              >
                {list.present ? 'Remove' : 'Add'}
              </Button>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={(event) => void createAndAdd(event)} className="flex flex-col gap-2">
        <Field id="new-watchlist-name" label="New watchlist" hint="Up to 100 characters.">
          <Input
            id="new-watchlist-name"
            value={name}
            maxLength={100}
            autoComplete="off"
            aria-describedby="new-watchlist-name-hint"
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
        <Button type="submit" disabled={!name.trim() || create.isPending || add.isPending}>
          Create and add
        </Button>
      </form>

      {message && (
        <p role="alert" className="text-sm text-tp-danger">
          {message}
        </p>
      )}
    </>
  )
}
