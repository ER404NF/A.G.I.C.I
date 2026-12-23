import { useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent, type JSX } from 'react'
import { queryKeys } from '../../api/query-keys'
import { Button } from '../../components/ui/button'
import { EmptyState } from '../../components/ui/empty-state'
import { ErrorState } from '../../components/ui/error-state'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Skeleton } from '../../components/ui/skeleton'
import { useToast } from '../../components/ui/toast'
import { usePageTitle } from '../../hooks/use-page-title'
import {
  moved,
  mutationMessage,
  useCreateWatchlist,
  useListsWithItems,
  useReorderWatchlists,
} from '../../services/watchlists.service'
import { ArchivedSection } from './archived-section'
import { ImportExport } from './import-export'
import { ListSection } from './list-section'

// M3.12: the place to organise watchlists — create, rename, reorder, archive, remove items,
// and import/export. There is no artificial limit on how many lists or instruments exist.
export function WatchlistsPage(): JSX.Element {
  usePageTitle('Watchlists')
  const state = useListsWithItems()
  const create = useCreateWatchlist()
  const reorder = useReorderWatchlists()
  const toast = useToast()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [message, setMessage] = useState<string | null>(null)

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!name.trim()) return
    setMessage(null)
    try {
      const created = await create.mutateAsync(name)
      toast.notify(`Created ${created.name}`)
      setName('')
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  async function moveList(index: number, delta: -1 | 1): Promise<void> {
    if (state.kind !== 'ready') return
    const next = moved(state.lists, index, delta)
    if (!next) return
    setMessage(null)
    try {
      await reorder.mutateAsync(next.map((l) => l.summary.watchlist_id))
    } catch (error) {
      setMessage(mutationMessage(error))
    }
  }

  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">Watchlists</h1>

      <form
        onSubmit={(event) => void submit(event)}
        className="flex flex-wrap items-end gap-2 rounded-tp-lg border border-tp-line bg-tp-panel p-4"
      >
        <div className="min-w-0 flex-1">
          <Field id="create-watchlist-name" label="New watchlist">
            <Input
              id="create-watchlist-name"
              value={name}
              maxLength={100}
              autoComplete="off"
              aria-describedby="create-watchlist-name-hint"
              onChange={(event) => setName(event.target.value)}
            />
          </Field>
        </div>
        <Button
          type="submit"
          variant="primary"
          size="lg"
          disabled={!name.trim() || create.isPending}
        >
          Create watchlist
        </Button>
        <p id="create-watchlist-name-hint" className="w-full text-xs text-tp-muted">
          Up to 100 characters.
        </p>
      </form>

      {message && (
        <p role="alert" className="text-sm text-tp-danger">
          {message}
        </p>
      )}

      {state.kind === 'loading' && (
        <div aria-busy="true" className="flex flex-col gap-3">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
        </div>
      )}
      {state.kind === 'error' && (
        <ErrorState
          title="Watchlists are unavailable"
          description="Nothing was changed."
          action={
            <Button
              onClick={() => void queryClient.invalidateQueries({ queryKey: queryKeys.watchlists })}
            >
              Try again
            </Button>
          }
        />
      )}
      {state.kind === 'ready' && state.lists.length === 0 && (
        <EmptyState
          title="No watchlists yet"
          description="Create one above, then add instruments from their own page: search for one and press Save. You can also import a file below."
        />
      )}
      {state.kind === 'ready' &&
        state.lists.map((list, index) => (
          <ListSection
            key={list.summary.watchlist_id}
            list={list}
            index={index}
            total={state.lists.length}
            onMoveList={(delta) => void moveList(index, delta)}
          />
        ))}

      <ArchivedSection />

      <ImportExport />
    </div>
  )
}
