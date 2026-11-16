// M6.173-M6.176: edit one indicator instance's parameters. Local validation is immediate; the
// server validates again on Apply and is the authority — a rejected Apply changes nothing.
import { useEffect, useId, useRef, useState, type JSX } from 'react'
import { Dialog } from 'radix-ui'
import type { ChosenIndicator } from '../chart-engine/chart-indicators'
import {
  defaultDraft,
  isDirty,
  toParameters,
  validateDraft,
  type Draft,
  type ParamValue,
} from '../../indicators/indicator-settings'
import type { IndicatorDefinition, IndicatorParam } from '../../indicators/indicator-registry'
import { Z } from '../../../lib/z-index'

export interface IndicatorSettingsPopoverProps {
  open: boolean
  definition: IndicatorDefinition
  instance: ChosenIndicator
  onApply: (parameters: Draft) => void
  // M6.172: style is presentation only and applies immediately (no Apply gate, no recalculation);
  // it always replaces the WHOLE style object server-side, so callers must pass the full one, not
  // just the key that changed.
  onApplyStyle: (style: Record<string, unknown>) => void
  onClose: () => void
}

// A neutral starting point for the colour picker, deliberately NOT one of the palette colours an
// indicator might already be using automatically (M5's `ChartColors.palette`), so switching on
// "Custom colour" always visibly changes something rather than silently matching the default.
const DEFAULT_CUSTOM_COLOR = '#888888'
const LINE_WIDTHS = [1, 2, 3, 4] as const
const LINE_WIDTH_VALUES = new Set<number>(LINE_WIDTHS)

function withoutKey(style: Record<string, unknown>, key: string): Record<string, unknown> {
  return Object.fromEntries(Object.entries(style).filter(([k]) => k !== key))
}

function fieldLabel(name: string): string {
  return name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, ' ')
}

function fromInstance(definition: IndicatorDefinition, instance: ChosenIndicator): Draft {
  const applied = defaultDraft(definition)
  for (const key of Object.keys(applied)) {
    if (instance.parameters[key] !== undefined) applied[key] = instance.parameters[key]
  }
  return applied
}

function ParamField({
  param,
  value,
  error,
  onChange,
}: {
  param: IndicatorParam
  value: ParamValue
  error: string | undefined
  onChange: (value: ParamValue) => void
}): JSX.Element {
  const id = useId()
  return (
    <label className="flex flex-col gap-1 text-sm text-tp-text-2">
      {fieldLabel(param.name)}
      {param.kind === 'enum' ? (
        <select
          id={id}
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value)}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
        >
          {param.choices.map((choice) => (
            <option key={choice} value={choice}>
              {choice}
            </option>
          ))}
        </select>
      ) : (
        <input
          id={id}
          type="number"
          inputMode={param.kind === 'int' ? 'numeric' : 'decimal'}
          step={param.kind === 'int' ? 1 : 'any'}
          min={param.minimum ?? undefined}
          max={param.maximum ?? undefined}
          value={value === null ? '' : String(value)}
          onChange={(event) => onChange(event.target.value === '' ? null : event.target.value)}
          aria-invalid={error !== undefined}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
        />
      )}
      {error !== undefined ? (
        <span role="alert" className="text-xs text-tp-negative">
          {error}
        </span>
      ) : null}
    </label>
  )
}

export function IndicatorSettingsPopover({
  open,
  definition,
  instance,
  onApply,
  onApplyStyle,
  onClose,
}: IndicatorSettingsPopoverProps): JSX.Element {
  const applied = fromInstance(definition, instance)
  const [draft, setDraft] = useState<Draft>(applied)
  const errors = validateDraft(definition, draft)
  const hasErrors = Object.keys(errors).length > 0
  const dirty = isDirty(definition, applied, draft)
  const hasCustomColor = typeof instance.style.color === 'string'
  const rawWidth = instance.style.line_width
  const currentWidth =
    typeof rawWidth === 'number' && LINE_WIDTH_VALUES.has(rawWidth) ? rawWidth : 2

  // The gear button that opens this lives in the CALLER (`indicator-menu.tsx`), not inside this
  // Dialog: Radix's own focus-restore only knows about a `Dialog.Trigger` it renders itself
  // (`context.triggerRef` in its source), so without one it has nothing to focus back on close.
  // Capturing whatever was focused right as this opens and restoring it ourselves via
  // `onCloseAutoFocus` gets the same "return focus to the trigger" behaviour the other dialogs get
  // for free from `Dialog.Trigger`.
  const restoreFocusRef = useRef<HTMLElement | null>(null)
  useEffect(() => {
    if (open) restoreFocusRef.current = document.activeElement as HTMLElement | null
  }, [open])

  // `open` must be a REAL prop, not a literal `true` unmounted by the caller instead: Radix's own
  // close lifecycle (including the focus restore above) runs when ITS `open` transitions
  // true -> false, not when the whole subtree is yanked away from outside without Radix ever
  // seeing that transition. `onOpenChange` is how Radix tells us it wants to close (Escape,
  // outside click, its own Close affordance), and those routes all go through the same `onClose`
  // as Cancel/Apply do. Built on the same `radix-ui` Dialog primitive as the app's other dialogs
  // (`save-to-watchlist.tsx`, `ai-placeholder-dialog.tsx`): Escape-to-close and a focus trap come
  // from the library, not hand-rolled (M6.347 item 276 — the earlier plain-`<div>` version had
  // neither).
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          aria-describedby={undefined}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            restoreFocusRef.current?.focus()
          }}
          className="fixed left-1/2 top-1/2 flex w-[min(20rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 rounded-tp-md border border-tp-line-strong bg-tp-panel p-3 shadow-2xl"
        >
          <Dialog.Title className="text-sm font-semibold text-tp-text">
            {definition.label} settings
          </Dialog.Title>
          {definition.parameters.map((param) => (
            <ParamField
              key={param.name}
              param={param}
              value={draft[param.name] ?? null}
              error={errors[param.name]}
              onChange={(value) => setDraft((current) => ({ ...current, [param.name]: value }))}
            />
          ))}
          <div className="flex flex-col gap-2 border-t border-tp-line pt-2">
            <span className="text-sm font-semibold text-tp-text">Style</span>
            <label className="flex items-center gap-2 text-sm text-tp-text-2">
              <input
                type="checkbox"
                checked={hasCustomColor}
                onChange={(event) => {
                  onApplyStyle(
                    event.target.checked
                      ? { ...instance.style, color: DEFAULT_CUSTOM_COLOR }
                      : withoutKey(instance.style, 'color'),
                  )
                }}
              />
              Custom colour
            </label>
            {hasCustomColor ? (
              <label className="flex items-center gap-2 text-sm text-tp-text-2">
                Line colour
                <input
                  type="color"
                  value={
                    typeof instance.style.color === 'string'
                      ? instance.style.color
                      : DEFAULT_CUSTOM_COLOR
                  }
                  onChange={(event) =>
                    onApplyStyle({ ...instance.style, color: event.target.value })
                  }
                  className="tp-target h-8 w-14 rounded-tp-md border border-tp-line-strong bg-tp-surface"
                />
              </label>
            ) : null}
            <label className="flex flex-col gap-1 text-sm text-tp-text-2">
              Line width
              <select
                value={currentWidth}
                onChange={(event) =>
                  onApplyStyle({ ...instance.style, line_width: Number(event.target.value) })
                }
                className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
              >
                {LINE_WIDTHS.map((width) => (
                  <option key={width} value={width}>
                    {width}px
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm text-tp-text"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={hasErrors || !dirty}
              onClick={() => {
                onApply(toParameters(definition, draft))
                onClose()
              }}
              className="tp-target rounded-tp-md bg-tp-accent px-3 text-sm font-semibold text-tp-on-accent disabled:opacity-50"
            >
              Apply
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
