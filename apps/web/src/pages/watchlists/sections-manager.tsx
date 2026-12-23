import { ArrowDown, ArrowUp, Pencil, Trash2 } from 'lucide-react'
import { useId, useState, type FormEvent, type JSX } from 'react'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { Input } from '../../components/ui/input'
import { Skeleton } from '../../components/ui/skeleton'
import {
  useAssignSection,
  useCreateSection,
  useDeleteSection,
  useRenameSection,
  useReorderSections,
  useSections,
} from '../../services/sections.service'

const ICON =
  'tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface disabled:opacity-40'

interface Item {
  instrument_id: string
  symbol: string
}

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'Could not reach the server. Nothing was changed.'
}

function Body({ watchlistId, items }: { watchlistId: string; items: Item[] }): JSX.Element {
  const layout = useSections(watchlistId)
  const create = useCreateSection(watchlistId)
  const rename = useRenameSection(watchlistId)
  const remove = useDeleteSection(watchlistId)
  const reorder = useReorderSections(watchlistId)
  const assign = useAssignSection(watchlistId)
  const [name, setName] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const newId = useId()

  async function run(action: () => Promise<unknown>): Promise<void> {
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(message(caught))
    }
  }

  if (layout.isPending) return <Skeleton className="h-16" />
  if (layout.isError || !layout.data) {
    return <p className="text-sm text-tp-text-2">Sections are unavailable right now.</p>
  }
  const sections = layout.data.sections
  const sectionOf = new Map<string, string>()
  for (const s of sections) for (const id of s.instrument_ids) sectionOf.set(id, s.section_id)

  function move(index: number, delta: -1 | 1): void {
    const ids = sections.map((s) => s.section_id)
    const [picked] = ids.splice(index, 1)
    if (picked === undefined) return
    ids.splice(index + delta, 0, picked)
    void run(() => reorder.mutateAsync(ids))
  }

  async function add(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    await run(async () => {
      await create.mutateAsync(name)
      setName('')
    })
  }

  return (
    <div className="flex flex-col gap-3">
      <p className="text-xs text-tp-muted">
        Sections only group how this list is shown. Deleting one keeps its instruments.
      </p>
      <ul className="flex flex-col gap-1">
        {sections.map((section, index) => (
          <li key={section.section_id} className="flex items-center gap-2">
            {editing === section.section_id ? (
              <form
                className="flex flex-1 items-center gap-2"
                onSubmit={(e) => {
                  e.preventDefault()
                  void run(async () => {
                    await rename.mutateAsync({ sectionId: section.section_id, name: draft })
                    setEditing(null)
                  })
                }}
              >
                <Input
                  aria-label="Section name"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                />
                <Button type="submit" variant="primary" disabled={!draft.trim()}>
                  Save
                </Button>
                <Button onClick={() => setEditing(null)}>Cancel</Button>
              </form>
            ) : (
              <>
                <span className="flex-1 text-sm font-semibold text-tp-text">
                  {section.name}{' '}
                  <span className="font-normal text-tp-muted">
                    · {section.instrument_ids.length}
                  </span>
                </span>
                <button
                  type="button"
                  aria-label={`Rename section ${section.name}`}
                  className={ICON}
                  onClick={() => {
                    setDraft(section.name)
                    setEditing(section.section_id)
                  }}
                >
                  <Pencil aria-hidden="true" className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Move section ${section.name} up`}
                  disabled={index === 0 || reorder.isPending}
                  className={ICON}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp aria-hidden="true" className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Move section ${section.name} down`}
                  disabled={index === sections.length - 1 || reorder.isPending}
                  className={ICON}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown aria-hidden="true" className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Delete section ${section.name}`}
                  className={ICON}
                  onClick={() => void run(() => remove.mutateAsync(section.section_id))}
                >
                  <Trash2 aria-hidden="true" className="h-4 w-4" />
                </button>
              </>
            )}
          </li>
        ))}
      </ul>

      <form onSubmit={(e) => void add(e)} className="flex items-center gap-2">
        <Input
          id={newId}
          aria-label="New section name"
          placeholder="New section, for example Crypto"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <Button
          type="submit"
          disabled={!name.trim() || create.isPending || sections.length >= layout.data.max_sections}
        >
          Add section
        </Button>
      </form>

      {sections.length > 0 && items.length > 0 && (
        <ul className="flex flex-col gap-1 border-t border-tp-line pt-2">
          {items.map((item) => (
            <li key={item.instrument_id} className="flex items-center justify-between gap-2">
              <span className="tp-data text-sm text-tp-text">{item.symbol}</span>
              <select
                aria-label={`Section for ${item.symbol}`}
                className="min-h-10 rounded-tp-md border border-tp-line-strong bg-tp-panel px-2 text-sm text-tp-text"
                value={sectionOf.get(item.instrument_id) ?? ''}
                disabled={assign.isPending}
                onChange={(e) =>
                  void run(() =>
                    assign.mutateAsync({
                      instrumentId: item.instrument_id,
                      sectionId: e.target.value === '' ? null : e.target.value,
                    }),
                  )
                }
              >
                <option value="">No section</option>
                {sections.map((s) => (
                  <option key={s.section_id} value={s.section_id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-sm text-tp-danger">
          {error}
        </p>
      )}
    </div>
  )
}

// Closed until opened, so a page full of watchlists does not ask the server about every list.
export function SectionsManager({
  watchlistId,
  name,
  items,
}: {
  watchlistId: string
  name: string
  items: Item[]
}): JSX.Element {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-3 border-t border-tp-line pt-2">
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? `Hide sections of ${name}` : `Sections of ${name}`}
      </Button>
      {open && (
        <div className="mt-2">
          <Body watchlistId={watchlistId} items={items} />
        </div>
      )}
    </div>
  )
}
