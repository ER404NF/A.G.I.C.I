// M6.140-M6.150: pick an indicator from the backend registry (grouped, searchable) and list the ones
// on the chart with a remove button each. It only chooses: the server calculates.
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from 'react'
import { ChevronDown, ChevronUp, Eye, EyeOff, Settings, X } from 'lucide-react'
import { MAX_CHOSEN, type ChosenIndicator } from '../chart-engine/chart-indicators'
import {
  groupForPicker,
  searchIndicators,
  type IndicatorDefinition,
} from '../../indicators/indicator-registry'
import type { Draft } from '../../indicators/indicator-settings'
import { seriesLabel } from '../../indicators/indicator-plots'
import { IndicatorSettingsPopover } from './indicator-settings-popover'

export interface IndicatorMenuProps {
  registry: readonly IndicatorDefinition[] | null
  chosen: readonly ChosenIndicator[]
  notes: readonly { instanceId: string; message: string }[]
  loading: boolean
  disabled?: boolean // e.g. the saved list is still loading: avoid a click that goes nowhere
  onAdd: (definition: IndicatorDefinition) => void
  onUpdate: (instanceId: string, parameters: Draft) => void
  onToggleVisible: (instanceId: string, visible: boolean) => void
  onReorder: (instanceId: string, direction: 'up' | 'down') => void
  onUpdateStyle: (instanceId: string, style: Record<string, unknown>) => void
  onRemove: (instanceId: string) => void
}

export function IndicatorMenu({
  registry,
  chosen,
  notes,
  loading,
  disabled = false,
  onAdd,
  onUpdate,
  onToggleVisible,
  onReorder,
  onUpdateStyle,
  onRemove,
}: IndicatorMenuProps): JSX.Element {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState<string | null>(null)
  const panelId = useId()
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const searchRef = useRef<HTMLInputElement | null>(null)
  const wasOpen = useRef(false)
  // Opening moves focus into the search box so typing works at once; closing (choosing a result, or
  // Escape) puts it back on the button that opened the picker. Without that, choosing a result by
  // keyboard removes the focused button and focus falls to the page (found with a real keyboard
  // walk: it landed on <body>), and the picker could only be dismissed by clicking its button again.
  useEffect(() => {
    if (open && !wasOpen.current) searchRef.current?.focus()
    wasOpen.current = open
  }, [open])
  const close = useCallback(() => {
    setOpen(false)
    setQuery('')
    triggerRef.current?.focus()
  }, [])
  const closeOnEscape = (event: KeyboardEvent): void => {
    if (event.key !== 'Escape' || !open) return
    event.preventDefault()
    close()
  }
  const definitions = useMemo(
    () => new Map((registry ?? []).map((d) => [d.indicator_id, d])),
    [registry],
  )
  const grouped = useMemo(
    () => groupForPicker(searchIndicators(registry ?? [], query)),
    [registry, query],
  )
  const full = chosen.length >= MAX_CHOSEN

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          ref={triggerRef}
          type="button"
          aria-expanded={open}
          aria-controls={panelId}
          disabled={registry === null || disabled}
          onClick={() => setOpen((value) => !value)}
          onKeyDown={closeOnEscape}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm font-semibold text-tp-text disabled:opacity-50"
        >
          Indicators
        </button>
        <ul aria-label="Indicators on the chart" className="flex flex-wrap gap-1">
          {chosen.map((item, index) => {
            const definition = definitions.get(item.indicatorId)
            const label = definition ? seriesLabel(definition, item.parameters) : item.indicatorId
            return (
              <li
                key={item.instanceId}
                className={`relative flex items-center gap-1 rounded-tp-md border border-tp-line bg-tp-elevated px-2 text-sm text-tp-text ${
                  item.visible ? '' : 'opacity-60'
                }`}
              >
                <span className="tp-data">{label}</span>
                <button
                  type="button"
                  aria-label={item.visible ? `Hide ${label}` : `Show ${label}`}
                  onClick={() => onToggleVisible(item.instanceId, !item.visible)}
                  className="tp-target inline-flex items-center justify-center text-tp-muted hover:text-tp-text"
                >
                  {item.visible ? (
                    <Eye aria-hidden="true" className="h-4 w-4" />
                  ) : (
                    <EyeOff aria-hidden="true" className="h-4 w-4" />
                  )}
                </button>
                <button
                  type="button"
                  aria-label={`Move ${label} up`}
                  disabled={index === 0}
                  onClick={() => onReorder(item.instanceId, 'up')}
                  className="tp-target inline-flex items-center justify-center text-tp-muted hover:text-tp-text disabled:opacity-30"
                >
                  <ChevronUp aria-hidden="true" className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Move ${label} down`}
                  disabled={index === chosen.length - 1}
                  onClick={() => onReorder(item.instanceId, 'down')}
                  className="tp-target inline-flex items-center justify-center text-tp-muted hover:text-tp-text disabled:opacity-30"
                >
                  <ChevronDown aria-hidden="true" className="h-4 w-4" />
                </button>
                {definition !== undefined && definition.parameters.length > 0 ? (
                  <button
                    type="button"
                    aria-label={`${label} settings`}
                    aria-expanded={editing === item.instanceId}
                    onClick={() =>
                      setEditing((current) =>
                        current === item.instanceId ? null : item.instanceId,
                      )
                    }
                    className="tp-target inline-flex items-center justify-center text-tp-muted hover:text-tp-text"
                  >
                    <Settings aria-hidden="true" className="h-4 w-4" />
                  </button>
                ) : null}
                <button
                  type="button"
                  aria-label={`Remove ${label}`}
                  onClick={() => onRemove(item.instanceId)}
                  className="tp-target inline-flex items-center justify-center text-tp-muted hover:text-tp-text"
                >
                  <X aria-hidden="true" className="h-4 w-4" />
                </button>
                {definition !== undefined && definition.parameters.length > 0 ? (
                  <IndicatorSettingsPopover
                    open={editing === item.instanceId}
                    definition={definition}
                    instance={item}
                    onApply={(parameters) => onUpdate(item.instanceId, parameters)}
                    onApplyStyle={(style) => onUpdateStyle(item.instanceId, style)}
                    onClose={() => setEditing(null)}
                  />
                ) : null}
              </li>
            )
          })}
        </ul>
        {loading ? <span className="text-sm text-tp-muted">Calculating…</span> : null}
      </div>

      {open && registry !== null ? (
        <div
          id={panelId}
          role="region"
          aria-label="Add an indicator"
          onKeyDown={closeOnEscape}
          className="max-h-72 overflow-auto rounded-tp-md border border-tp-line bg-tp-panel p-3"
        >
          <label className="flex flex-col gap-1 text-sm text-tp-text-2">
            Search indicators
            <input
              ref={searchRef}
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text"
            />
          </label>
          {full ? (
            <p role="status" className="mt-2 text-sm text-tp-text-2">
              At most {MAX_CHOSEN} indicators at a time. Remove one to add another.
            </p>
          ) : null}
          {grouped.map(({ group, indicators }) => (
            <section key={group} aria-label={group} className="mt-3">
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-tp-muted">
                {group}
              </h3>
              <ul className="flex flex-wrap gap-1">
                {indicators.map((definition) => (
                  <li key={definition.indicator_id}>
                    <button
                      type="button"
                      disabled={full}
                      onClick={() => {
                        onAdd(definition)
                        close()
                      }}
                      className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm text-tp-text disabled:opacity-50"
                    >
                      {definition.label}
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      ) : null}

      {notes.length > 0 ? (
        <ul aria-label="Indicator notes" className="text-sm text-tp-text-2">
          {notes.map((note, index) => (
            <li key={`${note.instanceId}-${index}`}>{note.message}</li>
          ))}
        </ul>
      ) : null}
    </div>
  )
}
