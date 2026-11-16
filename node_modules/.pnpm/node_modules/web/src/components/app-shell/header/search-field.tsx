import { useQuery } from '@tanstack/react-query'
import { Search } from 'lucide-react'
import { useId, useState, type JSX, type KeyboardEvent, type Ref } from 'react'
import { useNavigate } from 'react-router'
import { queryKeys } from '../../../api/query-keys'
import { useDebouncedValue } from '../../../hooks/use-debounced-value'
import { Z } from '../../../lib/z-index'
import { instrumentPath } from '../../../router/routes'
import {
  apiInstrumentSearchAdapter,
  describeResult,
  MAX_QUERY_CHARS,
  statusWarning,
  type InstrumentSearchAdapter,
  type InstrumentSearchResult,
} from '../../../services/instrument-search.adapter'

// M3.11.8: the search combobox (WAI-ARIA editable combobox with list
// autocomplete). Results come from the local instrument master — never a
// provider — and carry identity only. Enter / click opens the instrument; a
// symbol that exists on several markets shows every one with its market label
// (never a silent first-match). Empty results say so in terms of the enabled
// sources, not "this instrument does not exist".
export const EMPTY_RESULTS_COPY =
  'No matching instruments in the currently enabled instrument sources.'
export const SEARCH_DEBOUNCE_MS = 200

export interface SearchFieldProps {
  id: string
  inputRef?: Ref<HTMLInputElement>
  adapter?: InstrumentSearchAdapter
  autoFocus?: boolean
  // Distinct accessible names for the header field vs the Home hero field.
  label?: string
  size?: 'header' | 'hero'
  // Called after a result is chosen (e.g. to close the compact search dialog).
  onNavigate?: () => void
  // Where the field is used to pick an instrument for something else (a filter), a choice is
  // handed to the caller instead of opening the instrument's page.
  onSelect?: (result: InstrumentSearchResult) => void
  placeholder?: string
}

export function SearchField({
  id,
  inputRef,
  adapter = apiInstrumentSearchAdapter,
  autoFocus = false,
  label = 'Search markets',
  size = 'header',
  onNavigate,
  onSelect,
  placeholder = 'Search stocks, ETFs, FX, crypto…',
}: SearchFieldProps): JSX.Element {
  const navigate = useNavigate()
  const listboxId = useId()
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)

  const debounced = useDebouncedValue(query.trim(), SEARCH_DEBOUNCE_MS)
  const search = useQuery({
    queryKey: queryKeys.instrumentSearch(debounced),
    queryFn: ({ signal }) => adapter.search(debounced, signal),
    enabled: debounced.length > 0,
    staleTime: 30_000,
  })

  const settled = debounced === query.trim()
  const results = settled && search.data ? search.data : []
  const showPanel = open && query.trim().length > 0
  const busy = search.isFetching || !settled
  const failed = settled && search.isError
  const empty = settled && search.isSuccess && results.length === 0
  const activeIndex = results.length ? Math.min(active, results.length - 1) : -1

  function choose(result: InstrumentSearchResult): void {
    setOpen(false)
    setQuery('')
    if (onSelect) {
      onSelect(result)
      return
    }
    onNavigate?.()
    void navigate(instrumentPath(result.instrumentId))
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>): void {
    if (event.key === 'ArrowDown' && results.length) {
      event.preventDefault()
      setOpen(true)
      setActive((activeIndex + 1) % results.length)
    } else if (event.key === 'ArrowUp' && results.length) {
      event.preventDefault()
      setOpen(true)
      setActive((activeIndex - 1 + results.length) % results.length)
    } else if (event.key === 'Enter') {
      const chosen = results[activeIndex]
      if (showPanel && chosen) {
        event.preventDefault()
        choose(chosen)
      } else {
        event.preventDefault() // never submit/reload the page
      }
    } else if (event.key === 'Escape' && showPanel) {
      // First Escape closes the list; a second one is left to the surrounding dialog.
      event.stopPropagation()
      setOpen(false)
    }
  }

  let status = ''
  if (showPanel) {
    if (failed) status = 'Search is temporarily unavailable.'
    else if (busy) status = 'Searching…'
    else if (empty) status = EMPTY_RESULTS_COPY
    else if (results.length)
      status = `${results.length} result${results.length === 1 ? '' : 's'} available`
  }

  return (
    <form role="search" onSubmit={(event) => event.preventDefault()} className="relative w-full">
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <Search
        aria-hidden="true"
        className="pointer-events-none absolute left-3 top-1/2 h-5 w-5 -translate-y-1/2 text-tp-muted"
      />
      <input
        id={id}
        ref={inputRef}
        type="text"
        role="combobox"
        aria-expanded={showPanel && results.length > 0}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-activedescendant={
          showPanel && activeIndex >= 0 ? `${listboxId}-opt-${activeIndex}` : undefined
        }
        aria-keyshortcuts={onSelect ? undefined : 'Control+K Meta+K'}
        name="q"
        autoComplete="off"
        maxLength={MAX_QUERY_CHARS}
        autoFocus={autoFocus}
        placeholder={placeholder}
        value={query}
        onChange={(event) => {
          setQuery(event.target.value)
          setOpen(true)
          setActive(0)
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        className={`w-full rounded-tp-md border border-tp-line-strong bg-tp-panel pl-10 pr-3 text-tp-text placeholder:text-tp-muted ${
          size === 'hero' ? 'min-h-[52px] text-base sm:text-lg' : 'min-h-[var(--control-height-md)]'
        }`}
      />

      {showPanel && results.length > 0 && (
        <ul
          id={listboxId}
          role="listbox"
          aria-label={`${label} results`}
          style={{ zIndex: Z.popover }}
          className="absolute left-0 right-0 top-full mt-1 max-h-96 overflow-y-auto rounded-tp-md border border-tp-line-strong bg-tp-elevated py-1 shadow-2xl"
        >
          {results.map((result, index) => {
            const warning = statusWarning(result)
            return (
              <li
                key={result.instrumentId}
                id={`${listboxId}-opt-${index}`}
                role="option"
                aria-selected={index === activeIndex}
                // mousedown (not click) so the input keeps focus and blur cannot close
                // the list before the choice registers.
                onMouseDown={(event) => {
                  event.preventDefault()
                  choose(result)
                }}
                onMouseEnter={() => setActive(index)}
                className={`tp-target flex cursor-pointer flex-col px-3 py-2 ${
                  index === activeIndex ? 'bg-tp-surface' : ''
                }`}
              >
                <span className="flex items-baseline gap-2">
                  <span className="tp-data text-sm font-semibold text-tp-text">
                    {result.symbol}
                  </span>
                  {warning && (
                    <span className="rounded-tp-sm border border-tp-line-strong px-1 text-xs text-tp-text-2">
                      {warning}
                    </span>
                  )}
                </span>
                <span className="tp-wrap text-xs text-tp-text-2">{describeResult(result)}</span>
              </li>
            )
          })}
        </ul>
      )}

      {/* Always present (so the announcement is reliable) but out of flow, so a
          message never makes the 56px header taller. */}
      <p
        role="status"
        className={`absolute left-0 top-full mt-1 text-xs text-tp-text-2 ${
          status && !(results.length > 0 && showPanel)
            ? 'rounded-tp-sm border border-tp-line bg-tp-elevated px-2 py-1'
            : results.length > 0 && showPanel
              ? 'sr-only'
              : ''
        }`}
        style={{ zIndex: Z.popover }}
      >
        {status}
      </p>
    </form>
  )
}
