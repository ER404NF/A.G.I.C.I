import { useId, type JSX } from 'react'
import { ApiRequestError } from '../../../api/client'
import { Skeleton } from '../../../components/ui/skeleton'
import { useNewsStorage, useSetNewsStorage } from '../../../services/news-storage.service'

const NEVER = 'never'

function label(days: number): string {
  return days === 1 ? '1 day' : `${days} days`
}

// How old news is SHOWN. Nothing stored is changed or deleted: this only shortens what the
// headline list displays, and choosing a longer time (or "never") brings the full text back.
export function StorageSetting(): JSX.Element {
  const storage = useNewsStorage()
  const save = useSetNewsStorage()
  const id = useId()
  if (storage.isPending) return <Skeleton className="h-24" />
  if (storage.isError || !storage.data) {
    return <p className="text-sm text-tp-text-2">The storage setting is unavailable right now.</p>
  }
  const data = storage.data
  return (
    <section
      aria-label="News storage"
      className="flex flex-col gap-3 rounded-tp-md border border-tp-line bg-tp-panel p-4"
    >
      <h2 className="font-semibold text-tp-text">Storage</h2>
      <p className="text-sm text-tp-text-2">
        Older articles can be shown as a short two-line summary. Nothing is deleted: the full text
        stays saved and comes back if you change this.
      </p>
      <label htmlFor={id} className="text-sm font-semibold text-tp-text">
        Show articles as a short summary after
      </label>
      <select
        id={id}
        className="min-h-[var(--control-height-lg)] max-w-xs rounded-tp-md border border-tp-line-strong bg-tp-panel px-3 text-tp-text"
        value={data.shrink_after_days === null ? NEVER : String(data.shrink_after_days)}
        disabled={save.isPending}
        onChange={(e) => save.mutate(e.target.value === NEVER ? null : Number(e.target.value))}
      >
        {data.choices.map((days) => (
          <option key={days} value={String(days)}>
            {label(days)}
            {days === data.default_days ? ' (default)' : ''}
          </option>
        ))}
        <option value={NEVER}>Never (always show the full text)</option>
      </select>
      {save.isError && (
        <p role="alert" className="text-sm text-tp-danger">
          {save.error instanceof ApiRequestError
            ? save.error.shape.message
            : 'Could not save. Nothing was changed.'}
        </p>
      )}
      <p className="text-sm text-tp-text-2">
        {data.articles} articles saved · {data.shown_short} shown as a short summary right now.
      </p>
    </section>
  )
}
