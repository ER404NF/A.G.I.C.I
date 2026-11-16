import { useState, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { useToast } from '../../components/ui/toast'
import {
  mutationMessage,
  useArchivedWatchlists,
  useRestoreWatchlist,
} from '../../services/watchlists.service'

// Archived lists (M3.12.6): hidden, never destroyed. Restoring brings a list back with its
// items; if an active list has taken its name meanwhile the server says so and nothing changes.
export function ArchivedSection(): JSX.Element | null {
  const archived = useArchivedWatchlists()
  const restore = useRestoreWatchlist()
  const toast = useToast()
  const [message, setMessage] = useState<string | null>(null)

  if (archived.isPending || archived.isError || archived.data.length === 0) return null

  async function run(id: string, name: string): Promise<void> {
    setMessage(null)
    try {
      await restore.mutateAsync(id)
      toast.notify(`Restored ${name}`)
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  return (
    <section
      aria-labelledby="archived-heading"
      className="rounded-tp-lg border border-tp-line bg-tp-panel p-4"
    >
      <h2 id="archived-heading" className="text-lg font-semibold text-tp-text">
        Archived watchlists
      </h2>
      <p className="mt-1 text-sm text-tp-text-2">
        Hidden, not deleted. Restoring brings a list back with everything saved in it.
      </p>
      {message && (
        <p role="alert" className="mt-2 text-sm text-tp-danger">
          {message}
        </p>
      )}
      <ul className="mt-2 flex flex-col">
        {archived.data.map((list) => (
          <li
            key={list.watchlist_id}
            className="flex items-center justify-between gap-3 border-t border-tp-line py-2 first:border-t-0"
          >
            <span className="min-w-0">
              <span className="tp-wrap block font-semibold text-tp-text">{list.name}</span>
              <span className="text-xs text-tp-muted">
                {list.item_count} {list.item_count === 1 ? 'instrument' : 'instruments'}
              </span>
            </span>
            <Button
              disabled={restore.isPending}
              aria-label={`Restore ${list.name}`}
              onClick={() => void run(list.watchlist_id, list.name)}
            >
              Restore
            </Button>
          </li>
        ))}
      </ul>
    </section>
  )
}
