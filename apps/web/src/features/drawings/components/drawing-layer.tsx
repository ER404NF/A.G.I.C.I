// M7.91-M7.102: the drawing tools for one chart. A toolbar to pick a tool, a polite status line saying
// what the next click does, and an object list that is the keyboard/screen-reader route to every
// drawing (a canvas is invisible to assistive technology, M7.100). All behaviour lives in
// `useDrawingInteraction`; this only renders it.
import { useEffect, useRef, useState, type FormEvent, type JSX } from 'react'
import { isHexColor } from '../../../lib/color'
import { useDrawings } from '../../../services/drawings.service'
import { DRAWING_TOOLS, type DrawingStyle } from '../drawing.types'
import { MAX_TEXT_CHARS, describeDrawing } from '../drawing-text'
import { CHART_PRICE_BASIS, basisBadge, onChartPriceBasis } from '../drawing-visibility'
import { TOOL_CATALOG } from '../drawing-tools'
import {
  useDrawingInteraction,
  type DrawingChartPort,
  type StyleForm,
  type TextForm,
} from '../use-drawing-interaction'

// Short button captions; the full name is the accessible name and the tooltip.
const SHORT_LABEL: Record<(typeof DRAWING_TOOLS)[number], string> = {
  TREND_LINE: 'Trend',
  RAY: 'Ray',
  HORIZONTAL_RAY: 'H-ray',
  HORIZONTAL_LINE: 'H-line',
  VERTICAL_LINE: 'V-line',
  RECTANGLE: 'Box',
  ARROW: 'Arrow',
  TEXT: 'Text',
  PRICE_RANGE: 'Price',
  DATE_RANGE: 'Date',
  DATE_PRICE_RANGE: 'Date+price',
  FIB_RETRACEMENT: 'Fib',
  FIB_EXTENSION: 'Fib ext',
}

const MAGNET_LABEL: Record<'OFF' | 'WEAK' | 'STRONG', string> = {
  OFF: 'Off',
  WEAK: 'Weak',
  STRONG: 'Strong',
}

const BUTTON = 'tp-target rounded-tp-md border px-2 text-sm font-semibold disabled:opacity-50'
const IDLE_BUTTON = `${BUTTON} border-tp-line-strong bg-tp-surface text-tp-text`
const ACTIVE_BUTTON = `${BUTTON} border-tp-accent bg-tp-accent text-tp-on-accent`

function TextEditor({
  form,
  onSubmit,
  onCancel,
}: {
  form: TextForm
  onSubmit: (text: string) => void
  onCancel: () => void
}): JSX.Element {
  const input = useRef<HTMLInputElement | null>(null)
  useEffect(() => {
    input.current?.focus()
  }, [])
  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    onSubmit(input.current?.value ?? '')
  }
  return (
    <form
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onCancel()
        }
      }}
      className="flex flex-wrap items-end gap-2"
    >
      <label className="flex flex-col gap-1 text-sm text-tp-text-2">
        {form.mode === 'NEW' ? 'Text for the new drawing' : 'Drawing text'}
        <input
          ref={input}
          type="text"
          maxLength={MAX_TEXT_CHARS}
          defaultValue={form.initial}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-tp-text"
        />
      </label>
      <button type="submit" className={ACTIVE_BUTTON}>
        Save text
      </button>
      <button type="button" onClick={onCancel} className={IDLE_BUTTON}>
        Cancel
      </button>
    </form>
  )
}

// A value from the loosely-typed `DrawingStyle` record, narrowed to a usable hex or a fallback —
// never guessed at (M7.104: a color only reaches the form if it already IS one).
function hexOf(value: DrawingStyle[string] | undefined, fallback: string): string {
  return typeof value === 'string' && isHexColor(value) ? value : fallback
}

// One "Custom ___ color" checkbox plus the color picker it gates, shared by all four color fields
// below. Two SEPARATE labelling relationships, not one `<label>` wrapping both controls: a `<label>`
// around more than one form control makes an assistive-tech-exposed accessible name ambiguous (it
// gets built from ALL of the label's content, including the second control's own name) — found by a
// test that could not locate the checkbox by its plain "Custom ___ color" name once the color input's
// `aria-label` was folded into it. The checkbox keeps the `<label>`; the color input stands alone with
// only its own explicit `aria-label`.
function ColorField({
  name,
  label,
  initial,
  fallback,
  enabled,
  onEnabledChange,
}: {
  name: string
  label: string
  initial: DrawingStyle[string] | undefined
  fallback: string
  enabled: boolean
  onEnabledChange: (value: boolean) => void
}): JSX.Element {
  return (
    <div className="flex flex-col gap-1 text-sm text-tp-text-2">
      <label className="flex items-center gap-1">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => onEnabledChange(event.target.checked)}
        />
        {label}
      </label>
      <input
        name={name}
        type="color"
        aria-label={`${label} value`}
        defaultValue={hexOf(initial, fallback)}
        disabled={!enabled}
        className="h-8 w-14"
      />
    </div>
  )
}

// M7.103-M7.104: every field here is presentation-only, already applied by the renderer and accepted
// by the server's style allow-list — this form only decides which of them to SHOW (`form.showFill`/
// `form.showText`) and collects what the person picks. Unchecking a "Custom ___ color" box omits that
// field from what is submitted entirely, so the drawing falls back to the theme's own default color
// rather than persisting a theme-resolved hex (M7.104 again).
function StyleEditor({
  form,
  onSubmit,
  onCancel,
}: {
  form: StyleForm
  onSubmit: (style: DrawingStyle) => void
  onCancel: () => void
}): JSX.Element {
  const initial = form.initial
  const [customColor, setCustomColor] = useState(isHexColor(String(initial.color ?? '')))
  const [customFill, setCustomFill] = useState(isHexColor(String(initial.fill_color ?? '')))
  const [customText, setCustomText] = useState(isHexColor(String(initial.text_color ?? '')))
  const [customBackground, setCustomBackground] = useState(
    isHexColor(String(initial.background_color ?? '')),
  )
  // Nothing in this form auto-focuses an input the way `TextEditor` focuses its one text field, so
  // without this the form's own Escape handler below is unreachable: focus stays on the "Style" button
  // that opened it (outside this subtree), and the keydown never bubbles through here at all. A plain
  // `<form>` cannot normally receive focus; `tabIndex={-1}` makes it a valid, if untabbable, target.
  const formRef = useRef<HTMLFormElement | null>(null)
  useEffect(() => {
    formRef.current?.focus()
  }, [])

  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const style: DrawingStyle = {
      line_width: Number(data.get('line_width')) || 2,
      line_style: String(data.get('line_style') ?? 'solid'),
    }
    if (customColor) style.color = String(data.get('color'))
    if (form.showFill) {
      if (customFill) style.fill_color = String(data.get('fill_color'))
      style.fill_opacity = Number(data.get('fill_opacity'))
    }
    if (form.showText) {
      if (customText) style.text_color = String(data.get('text_color'))
      if (customBackground) style.background_color = String(data.get('background_color'))
      style.font_size = Number(data.get('font_size')) || 14
      style.bold = data.get('bold') === 'on'
      style.italic = data.get('italic') === 'on'
    }
    onSubmit(style)
  }

  return (
    <form
      ref={formRef}
      tabIndex={-1}
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          // never let this bubble to the chart's own Escape handling: that means "deselect", but
          // cancelling a style edit should leave the drawing selected, just as cancelling text does
          event.stopPropagation()
          onCancel()
        }
      }}
      className="flex flex-wrap items-end gap-3 rounded-tp-md border border-tp-line p-2"
    >
      <ColorField
        name="color"
        label="Custom color"
        initial={initial.color}
        fallback="#6aa5ff"
        enabled={customColor}
        onEnabledChange={setCustomColor}
      />
      <label className="flex flex-col gap-1 text-sm text-tp-text-2">
        Line width
        <input
          name="line_width"
          type="number"
          min={1}
          max={10}
          defaultValue={typeof initial.line_width === 'number' ? initial.line_width : 2}
          className="tp-target w-16 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
        />
      </label>
      <label className="flex flex-col gap-1 text-sm text-tp-text-2">
        Line style
        <select
          name="line_style"
          defaultValue={typeof initial.line_style === 'string' ? initial.line_style : 'solid'}
          className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
        >
          <option value="solid">Solid</option>
          <option value="dashed">Dashed</option>
          <option value="dotted">Dotted</option>
        </select>
      </label>
      {form.showFill ? (
        <>
          <ColorField
            name="fill_color"
            label="Custom fill color"
            initial={initial.fill_color}
            fallback="#6aa5ff"
            enabled={customFill}
            onEnabledChange={setCustomFill}
          />
          <label className="flex flex-col gap-1 text-sm text-tp-text-2">
            Fill opacity
            <input
              name="fill_opacity"
              type="number"
              min={0}
              max={1}
              step={0.05}
              defaultValue={typeof initial.fill_opacity === 'number' ? initial.fill_opacity : 0.12}
              className="tp-target w-20 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
            />
          </label>
        </>
      ) : null}
      {form.showText ? (
        <>
          <ColorField
            name="text_color"
            label="Custom text color"
            initial={initial.text_color}
            fallback="#c9d1d9"
            enabled={customText}
            onEnabledChange={setCustomText}
          />
          <ColorField
            name="background_color"
            label="Custom background color"
            initial={initial.background_color}
            fallback="#101010"
            enabled={customBackground}
            onEnabledChange={setCustomBackground}
          />
          <label className="flex flex-col gap-1 text-sm text-tp-text-2">
            Font size
            <input
              name="font_size"
              type="number"
              min={8}
              max={72}
              defaultValue={typeof initial.font_size === 'number' ? initial.font_size : 14}
              className="tp-target w-16 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
            />
          </label>
          <label className="flex items-center gap-2 text-sm text-tp-text-2">
            <input name="bold" type="checkbox" defaultChecked={initial.bold === true} />
            Bold
          </label>
          <label className="flex items-center gap-2 text-sm text-tp-text-2">
            <input name="italic" type="checkbox" defaultChecked={initial.italic === true} />
            Italic
          </label>
        </>
      ) : null}
      <button type="submit" className={ACTIVE_BUTTON}>
        Save style
      </button>
      <button type="button" onClick={onCancel} className={IDLE_BUTTON}>
        Cancel
      </button>
    </form>
  )
}

export interface DrawingLayerProps {
  port: DrawingChartPort | null
  container: HTMLElement | null
  instrumentId: string
  timeframeSeconds: number
}

function timeLabel(timeNs: bigint): string {
  return `${new Date(Number(timeNs / 1_000_000n)).toISOString().slice(0, 16).replace('T', ' ')} UTC`
}

export function DrawingLayer({
  port,
  container,
  instrumentId,
  timeframeSeconds,
}: DrawingLayerProps): JSX.Element {
  const drawings = useDrawings(instrumentId)
  const interaction = useDrawingInteraction({
    port,
    container,
    instrumentId,
    drawings,
    timeframeSeconds,
  })
  const count = drawings.drawings.length

  // Submitting or cancelling the text/style form removes its own focused control (the input, or
  // "Save"/"Cancel") from the DOM; browsers do not pick a new focus target on their own, so it falls
  // back to <body> — OUTSIDE this subtree — silently breaking Ctrl+Z/Delete/Undo (and every other
  // keyboard shortcut below) until the person clicks something in here again. Found live, editing a
  // drawing's style and then trying Ctrl+Z. Refocusing THIS wrapper on the open->closed transition
  // (never on mount, so a freshly-loaded chart isn't auto-focused) keeps every shortcut reachable.
  const wrapperRef = useRef<HTMLDivElement | null>(null)
  const formWasOpenRef = useRef(false)
  const formIsOpen = interaction.textForm !== null || interaction.styleForm !== null
  useEffect(() => {
    if (formWasOpenRef.current && !formIsOpen) wrapperRef.current?.focus()
    formWasOpenRef.current = formIsOpen
  }, [formIsOpen])

  return (
    <div
      ref={wrapperRef}
      tabIndex={-1}
      className="flex flex-col gap-2"
      // Shortcuts (Escape, Delete, Undo/Redo) work from the toolbar too, not only while the chart
      // itself has focus: it and the chart canvas are siblings, so this never double-fires — a key
      // pressed while the canvas has focus never reaches this separate subtree at all. The resolver
      // itself already ignores keys that mean nothing here (typing in a button is not text input).
      onKeyDown={(event) => interaction.onKeyDown(event.nativeEvent)}
    >
      <div role="toolbar" aria-label="Drawing tools" className="flex flex-wrap items-center gap-1">
        {DRAWING_TOOLS.map((tool) => (
          <button
            key={tool}
            type="button"
            aria-label={TOOL_CATALOG[tool].label}
            title={TOOL_CATALOG[tool].label}
            aria-pressed={interaction.armedTool === tool}
            disabled={port === null}
            onClick={() => interaction.arm(tool)}
            className={interaction.armedTool === tool ? ACTIVE_BUTTON : IDLE_BUTTON}
          >
            {SHORT_LABEL[tool]}
          </button>
        ))}
        <label className="flex items-center gap-2 px-2 text-sm text-tp-text-2">
          <input
            type="checkbox"
            checked={interaction.keepDrawing}
            onChange={(event) => interaction.setKeepDrawing(event.target.checked)}
          />
          Keep drawing
        </label>
        <button
          type="button"
          disabled={interaction.state.name !== 'SELECTED'}
          onClick={interaction.deleteSelected}
          className={IDLE_BUTTON}
        >
          Delete selected drawing
        </button>
        <button
          type="button"
          disabled={!interaction.canCopy}
          onClick={interaction.copySelected}
          className={IDLE_BUTTON}
        >
          Copy
        </button>
        <button type="button" onClick={interaction.pasteFromClipboard} className={IDLE_BUTTON}>
          Paste
        </button>
        <button
          type="button"
          disabled={!interaction.canDuplicate}
          onClick={interaction.duplicateSelected}
          className={IDLE_BUTTON}
        >
          Duplicate
        </button>
        <button
          type="button"
          disabled={!interaction.canUndo}
          onClick={interaction.undo}
          className={IDLE_BUTTON}
        >
          Undo
        </button>
        <button
          type="button"
          disabled={!interaction.canRedo}
          onClick={interaction.redo}
          className={IDLE_BUTTON}
        >
          Redo
        </button>
        <button
          type="button"
          aria-pressed={interaction.magnetMode !== 'OFF'}
          onClick={interaction.cycleMagnetMode}
          className={interaction.magnetMode === 'OFF' ? IDLE_BUTTON : ACTIVE_BUTTON}
          title="Snap placed and dragged points to the nearest candle's open, high, low or close"
        >
          Magnet: {MAGNET_LABEL[interaction.magnetMode]}
        </button>
      </div>

      <p aria-live="polite" aria-atomic="true" className="min-h-5 text-sm text-tp-text-2">
        {interaction.statusText}
      </p>

      {interaction.textForm !== null ? (
        <TextEditor
          key={interaction.textForm.mode}
          form={interaction.textForm}
          onSubmit={interaction.submitText}
          onCancel={interaction.cancelText}
        />
      ) : null}

      {interaction.styleForm !== null ? (
        <StyleEditor
          key={interaction.styleForm.drawingId}
          form={interaction.styleForm}
          onSubmit={interaction.submitStyle}
          onCancel={interaction.cancelStyle}
        />
      ) : null}

      {interaction.basisHidden.length > 0 ? (
        <p role="status" className="text-sm text-tp-text-2">
          {interaction.basisHidden.length === 1
            ? '1 drawing is hidden'
            : `${interaction.basisHidden.length} drawings are hidden`}
          : made on a different price basis than this chart ({CHART_PRICE_BASIS}). Nothing was
          changed or converted.
        </p>
      ) : null}

      {interaction.notice !== null || drawings.message !== null || drawings.isError ? (
        <p role="alert" className="text-sm text-tp-text-2">
          {interaction.notice ??
            drawings.message ??
            'Your drawings could not be loaded. Nothing was changed.'}
        </p>
      ) : null}

      {count > 0 ? (
        <details className="text-sm text-tp-text-2">
          <summary className="tp-target cursor-pointer text-tp-text">
            Drawings on this chart ({count})
          </summary>
          <ul aria-label="Drawings on this chart" className="mt-1 flex flex-col gap-1">
            {drawings.drawings.map((entry) => {
              const { drawing } = entry
              const chosen = interaction.selectedId === drawing.id
              if (!onChartPriceBasis(entry.priceBasis)) {
                // M7.57: not drawn, so nothing to pick, move or restyle: only the explanation and
                // the way to remove it
                return (
                  <li
                    key={drawing.id}
                    className="flex flex-wrap items-center gap-2 rounded-tp-md border border-tp-line px-2"
                  >
                    <span className="min-w-0 flex-1">
                      {describeDrawing(drawing, {
                        formatTime: timeLabel,
                        formatPrice: (p) => p,
                        selected: false,
                      })}
                    </span>
                    <span className="rounded-tp-md border border-tp-line-strong px-2 text-tp-text">
                      {basisBadge(entry.priceBasis)}
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        interaction.select(drawing.id)
                        interaction.deleteSelected()
                      }}
                      className={IDLE_BUTTON}
                    >
                      Delete
                    </button>
                  </li>
                )
              }
              return (
                <li
                  key={drawing.id}
                  className="flex flex-wrap items-center gap-2 rounded-tp-md border border-tp-line px-2"
                >
                  <span className="min-w-0 flex-1">
                    {describeDrawing(drawing, {
                      formatTime: timeLabel,
                      formatPrice: (p) => p,
                      selected: false,
                    })}
                  </span>
                  <button
                    type="button"
                    aria-pressed={chosen}
                    onClick={() => interaction.select(chosen ? null : drawing.id)}
                    className={chosen ? ACTIVE_BUTTON : IDLE_BUTTON}
                  >
                    {chosen ? 'Deselect' : 'Select'}
                  </button>
                  {TOOL_CATALOG[drawing.tool].supportsText ? (
                    <button
                      type="button"
                      onClick={() => interaction.startEditText(drawing.id)}
                      className={IDLE_BUTTON}
                    >
                      Edit text
                    </button>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => interaction.startEditStyle(drawing.id)}
                    className={IDLE_BUTTON}
                  >
                    Style
                  </button>
                  <button
                    type="button"
                    aria-pressed={drawing.hidden}
                    onClick={() => interaction.toggleHidden(drawing.id)}
                    className={IDLE_BUTTON}
                  >
                    {drawing.hidden ? 'Show' : 'Hide'}
                  </button>
                  <button
                    type="button"
                    aria-pressed={drawing.locked}
                    onClick={() => interaction.toggleLocked(drawing.id)}
                    className={IDLE_BUTTON}
                  >
                    {drawing.locked ? 'Unlock' : 'Lock'}
                  </button>
                  <button
                    type="button"
                    title="Bring forward one step"
                    onClick={() => interaction.reorder(drawing.id, 'FORWARD')}
                    className={IDLE_BUTTON}
                  >
                    Fwd
                  </button>
                  <button
                    type="button"
                    title="Send backward one step"
                    onClick={() => interaction.reorder(drawing.id, 'BACKWARD')}
                    className={IDLE_BUTTON}
                  >
                    Bwd
                  </button>
                  <button
                    type="button"
                    title="Bring to front"
                    onClick={() => interaction.reorder(drawing.id, 'FRONT')}
                    className={IDLE_BUTTON}
                  >
                    Front
                  </button>
                  <button
                    type="button"
                    title="Send to back"
                    onClick={() => interaction.reorder(drawing.id, 'BACK')}
                    className={IDLE_BUTTON}
                  >
                    Back
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      interaction.select(drawing.id)
                      interaction.deleteSelected()
                    }}
                    className={IDLE_BUTTON}
                  >
                    Delete
                  </button>
                </li>
              )
            })}
          </ul>
        </details>
      ) : null}
    </div>
  )
}
