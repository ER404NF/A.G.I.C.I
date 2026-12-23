// M7.91-M7.102: the drawing tools for one chart. A toolbar to pick a tool, a polite status line saying
// what the next click does, and an object list that is the keyboard/screen-reader route to every
// drawing (a canvas is invisible to assistive technology, M7.100). All behaviour lives in
// `useDrawingInteraction`; this only renders it.
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type JSX,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import { createPortal } from 'react-dom'
import { isHexColor } from '../../../lib/color'
import { useMediaQuery } from '../../../hooks/use-media-query'
import { useDrawings } from '../../../services/drawings.service'
import { compareExact, parseExact } from '../../../lib/exact-decimal'
import {
  defaultLevels,
  MAX_COLOR_TOKEN_CHARS,
  MAX_LEVEL_LABEL_CHARS,
  MAX_LEVELS,
  validateLevels,
  type FibLevel,
} from '../drawing-fib'
import {
  DRAWING_TOOLS,
  type Drawing,
  type DrawingStyle,
  type Point,
  type Rect,
} from '../drawing.types'
import { MAX_TEXT_CHARS, describeDrawing } from '../drawing-text'
import { CHART_PRICE_BASIS, basisBadge, onChartPriceBasis } from '../drawing-visibility'
import { TOOL_CATALOG } from '../drawing-tools'
import {
  useDrawingInteraction,
  type DrawingChartPort,
  type FibLevelsForm,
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

type MobileCategory = 'Lines' | 'Shapes' | 'Measure' | 'Fib' | 'Text' | 'Manage'

const MOBILE_CATEGORIES: readonly {
  label: MobileCategory
  tools: readonly (typeof DRAWING_TOOLS)[number][]
}[] = [
  {
    label: 'Lines',
    tools: ['TREND_LINE', 'RAY', 'HORIZONTAL_RAY', 'HORIZONTAL_LINE', 'VERTICAL_LINE', 'ARROW'],
  },
  { label: 'Shapes', tools: ['RECTANGLE'] },
  { label: 'Measure', tools: ['PRICE_RANGE', 'DATE_RANGE', 'DATE_PRICE_RANGE'] },
  { label: 'Fib', tools: ['FIB_RETRACEMENT', 'FIB_EXTENSION'] },
  { label: 'Text', tools: ['TEXT'] },
  { label: 'Manage', tools: [] },
]

const MAGNET_LABEL: Record<'OFF' | 'WEAK' | 'STRONG', string> = {
  OFF: 'Off',
  WEAK: 'Weak',
  STRONG: 'Strong',
}

const BUTTON = 'tp-target rounded-tp-md border px-2 text-sm font-semibold disabled:opacity-50'
const IDLE_BUTTON = `${BUTTON} border-tp-line-strong bg-tp-surface text-tp-text`

const TOOLBAR_CONTROL = 'button:not(:disabled), input:not(:disabled)'

// WAI-ARIA toolbar keyboard behavior, without roving tabindex: Tab still reaches every native
// control and can leave the toolbar, while arrows provide the faster linear route expected by M7.127.
function navigateToolbar(event: ReactKeyboardEvent<HTMLDivElement>): void {
  const target = event.target
  if (!(target instanceof HTMLElement)) return
  const current = target.closest<HTMLElement>(TOOLBAR_CONTROL)
  if (current === null || !event.currentTarget.contains(current)) return
  const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(TOOLBAR_CONTROL))
  const currentIndex = controls.indexOf(current)
  if (currentIndex === -1 || controls.length === 0) return

  let nextIndex: number
  switch (event.key) {
    case 'ArrowRight':
    case 'ArrowDown':
      nextIndex = (currentIndex + 1) % controls.length
      break
    case 'ArrowLeft':
    case 'ArrowUp':
      nextIndex = (currentIndex - 1 + controls.length) % controls.length
      break
    case 'Home':
      nextIndex = 0
      break
    case 'End':
      nextIndex = controls.length - 1
      break
    default:
      return
  }
  event.preventDefault()
  controls[nextIndex]?.focus()
}
const ACTIVE_BUTTON = `${BUTTON} border-tp-accent bg-tp-accent text-tp-on-accent`

interface ContextToolbarPosition extends Point {
  below: boolean
}

function inside(point: Point, pane: Rect): boolean {
  return (
    point.x >= pane.left && point.x <= pane.right && point.y >= pane.top && point.y <= pane.bottom
  )
}

// Return the midpoint of the visible part of a segment. This keeps the toolbar available when both
// stored handles are outside the pane but the drawing between them is still on screen.
function clippedSegmentMidpoint(a: Point, b: Point, pane: Rect): Point | null {
  const dx = b.x - a.x
  const dy = b.y - a.y
  let start = 0
  let end = 1
  for (const [p, q] of [
    [-dx, a.x - pane.left],
    [dx, pane.right - a.x],
    [-dy, a.y - pane.top],
    [dy, pane.bottom - a.y],
  ] as const) {
    if (p === 0) {
      if (q < 0) return null
      continue
    }
    const ratio = q / p
    if (p < 0) start = Math.max(start, ratio)
    else end = Math.min(end, ratio)
    if (start > end) return null
  }
  const middle = (start + end) / 2
  return { x: a.x + dx * middle, y: a.y + dy * middle }
}

function contextToolbarPosition(
  port: DrawingChartPort,
  drawing: Drawing,
): ContextToolbarPosition | null {
  const pane = port.paneRect()
  if (pane.right <= pane.left || pane.bottom <= pane.top) return null
  const centre = { x: (pane.left + pane.right) / 2, y: (pane.top + pane.bottom) / 2 }
  const points = drawing.anchors.flatMap((anchor) => {
    const projected = port.projectAnchor(anchor)
    if (projected === null) return []
    return [
      {
        x: anchor.timeNs === null ? centre.x : projected.x,
        y: anchor.price === null ? centre.y : projected.y,
      },
    ]
  })
  const visible = points.filter((point) => inside(point, pane))
  let anchor: Point | null = null
  if (visible.length > 0) {
    anchor = {
      x: visible.reduce((sum, point) => sum + point.x, 0) / visible.length,
      y: visible.reduce((sum, point) => sum + point.y, 0) / visible.length,
    }
  } else {
    for (let index = 1; index < points.length && anchor === null; index += 1) {
      anchor = clippedSegmentMidpoint(points[index - 1]!, points[index]!, pane)
    }
  }
  if (anchor === null || !Number.isFinite(anchor.x) || !Number.isFinite(anchor.y)) return null
  return { ...anchor, below: anchor.y - pane.top < 64 }
}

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

function FibLevelsEditor({
  form,
  onSubmit,
  onCancel,
}: {
  form: FibLevelsForm
  onSubmit: (levels: FibLevel[]) => void
  onCancel: () => void
}): JSX.Element {
  const [levels, setLevels] = useState(() => form.levels.map((level) => ({ ...level })))
  const [error, setError] = useState<string | null>(null)
  const formRef = useRef<HTMLFormElement | null>(null)
  useEffect(() => formRef.current?.focus(), [])

  function replace(index: number, change: Partial<FibLevel>): void {
    setLevels((current) =>
      current.map((level, levelIndex) => (levelIndex === index ? { ...level, ...change } : level)),
    )
    setError(null)
  }

  function submit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault()
    const problem = validateLevels(levels)
    if (problem !== null) {
      setError(problem)
      return
    }
    onSubmit(levels)
  }

  function sortByRatio(): void {
    const problem = validateLevels(levels)
    if (problem !== null) {
      setError(problem)
      return
    }
    setLevels((current) =>
      current
        .map((level, index) => ({ level, index }))
        .sort(
          (left, right) =>
            compareExact(parseExact(left.level.ratio), parseExact(right.level.ratio)) ||
            left.index - right.index,
        )
        .map(({ level }) => level),
    )
    setError(null)
  }

  return (
    <form
      ref={formRef}
      tabIndex={-1}
      aria-label="Fibonacci level settings"
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          event.stopPropagation()
          onCancel()
        }
      }}
      className="flex flex-col gap-2 rounded-tp-md border border-tp-line p-2"
    >
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm text-tp-text-2">
          <thead>
            <tr>
              <th>Visible</th>
              <th>Ratio</th>
              <th>Color</th>
              <th>Label</th>
              <th>Delete</th>
            </tr>
          </thead>
          <tbody>
            {levels.map((level, index) => (
              <tr key={index}>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Level ${index + 1} visible`}
                    checked={level.visible}
                    onChange={(event) => replace(index, { visible: event.target.checked })}
                  />
                </td>
                <td>
                  <input
                    type="text"
                    aria-label={`Level ${index + 1} ratio`}
                    value={level.ratio}
                    onChange={(event) => replace(index, { ratio: event.target.value })}
                    className="tp-target w-24 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
                  />
                </td>
                <td>
                  <input
                    type="text"
                    maxLength={MAX_COLOR_TOKEN_CHARS}
                    aria-label={`Level ${index + 1} color`}
                    value={level.colorToken}
                    onChange={(event) => replace(index, { colorToken: event.target.value })}
                    className="tp-target w-28 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
                  />
                </td>
                <td>
                  <input
                    type="text"
                    maxLength={MAX_LEVEL_LABEL_CHARS}
                    aria-label={`Level ${index + 1} label`}
                    value={level.label ?? ''}
                    onChange={(event) => replace(index, { label: event.target.value || null })}
                    className="tp-target w-32 rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
                  />
                </td>
                <td>
                  <button
                    type="button"
                    aria-label={`Delete level ${index + 1}`}
                    disabled={levels.length === 1}
                    onClick={() => setLevels((current) => current.filter((_, i) => i !== index))}
                    className={IDLE_BUTTON}
                  >
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {error !== null ? (
        <p role="alert" className="text-sm text-tp-danger">
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={levels.length >= MAX_LEVELS}
          onClick={() => setLevels((current) => [...current, defaultLevels(['0'])[0]!])}
          className={IDLE_BUTTON}
        >
          Add level
        </button>
        <button
          type="button"
          onClick={() => {
            setLevels(defaultLevels(form.defaultRatios))
            setError(null)
          }}
          className={IDLE_BUTTON}
        >
          Reset project defaults
        </button>
        <button type="button" onClick={sortByRatio} className={IDLE_BUTTON}>
          Sort by ratio
        </button>
        <button type="submit" className={ACTIVE_BUTTON}>
          Apply levels
        </button>
        <button type="button" onClick={onCancel} className={IDLE_BUTTON}>
          Cancel
        </button>
      </div>
    </form>
  )
}

export interface DrawingLayerProps {
  port: DrawingChartPort | null
  container: HTMLElement | null
  instrumentId: string
  layoutId: string | null
  chartSlotId: string | null
  timeframeSeconds: number
}

function timeLabel(timeNs: bigint): string {
  return `${new Date(Number(timeNs / 1_000_000n)).toISOString().slice(0, 16).replace('T', ' ')} UTC`
}

export function DrawingLayer({
  port,
  container,
  instrumentId,
  layoutId,
  chartSlotId,
  timeframeSeconds,
}: DrawingLayerProps): JSX.Element {
  const compact = useMediaQuery('(max-width: 639px)')
  const [mobileCategory, setMobileCategory] = useState<MobileCategory>('Lines')
  const drawings = useDrawings(instrumentId, layoutId, chartSlotId)
  const interaction = useDrawingInteraction({
    port,
    container,
    instrumentId,
    drawings,
    timeframeSeconds,
  })
  const count = drawings.drawings.length

  const onTreeItemKeyDown = (
    event: ReactKeyboardEvent<HTMLLIElement>,
    drawingId: string,
    selected: boolean,
  ): void => {
    // Buttons inside a tree item keep their native keyboard behavior. The row itself implements the
    // standard single-select tree navigation that a canvas cannot provide (M7.100).
    if (event.target !== event.currentTarget) return
    const items = Array.from(
      event.currentTarget.parentElement?.querySelectorAll<HTMLElement>('[role="treeitem"]') ?? [],
    )
    const index = items.indexOf(event.currentTarget)
    let target: HTMLElement | undefined
    switch (event.key) {
      case 'ArrowDown':
        target = items[Math.min(items.length - 1, index + 1)]
        break
      case 'ArrowUp':
        target = items[Math.max(0, index - 1)]
        break
      case 'Home':
        target = items[0]
        break
      case 'End':
        target = items.at(-1)
        break
      case 'Enter':
      case ' ':
        event.preventDefault()
        interaction.select(selected ? null : drawingId)
        return
      default:
        return
    }
    event.preventDefault()
    target?.focus()
  }

  // Submitting or cancelling an editor removes its own focused control (the input, or
  // "Save"/"Cancel") from the DOM; browsers do not pick a new focus target on their own, so it falls
  // back to <body> — OUTSIDE this subtree — silently breaking Ctrl+Z/Delete/Undo (and every other
  // keyboard shortcut below) until the person clicks something in here again. Found live, editing a
  // drawing's style and then trying Ctrl+Z. Refocusing THIS wrapper on the open->closed transition
  // (never on mount, so a freshly-loaded chart isn't auto-focused) keeps every shortcut reachable.
  const wrapperRef = useRef<HTMLDivElement | null>(null)
  const formWasOpenRef = useRef(false)
  const formIsOpen =
    interaction.textForm !== null ||
    interaction.styleForm !== null ||
    interaction.fibLevelsForm !== null
  useEffect(() => {
    if (formWasOpenRef.current && !formIsOpen) wrapperRef.current?.focus()
    formWasOpenRef.current = formIsOpen
  }, [formIsOpen])

  // Geometry changes already render this component. Chart-only changes do not, so subscribe to the
  // controller's invalidation signal and re-project rather than retaining a pixel coordinate.
  const [, setViewRevision] = useState(0)
  useEffect(() => {
    if (port === null) return undefined
    return port.subscribeDrawingView(() => setViewRevision((revision) => revision + 1))
  }, [port])

  const toolButtons = (tools: readonly (typeof DRAWING_TOOLS)[number][]) =>
    tools.map((tool) => (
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
    ))

  const manageControls = (
    <>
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
    </>
  )

  const selectedItem = interaction.items.find((item) => item.drawing.id === interaction.selectedId)
  const contextPosition =
    port === null || selectedItem === undefined
      ? null
      : contextToolbarPosition(port, selectedItem.drawing)
  const contextToolbar =
    container !== null && contextPosition !== null && selectedItem !== undefined
      ? createPortal(
          <div
            className="pointer-events-none absolute z-30"
            style={{
              left: contextPosition.x,
              top: contextPosition.y,
              transform: contextPosition.below
                ? 'translate(-50%, 10px)'
                : 'translate(-50%, calc(-100% - 10px))',
            }}
            data-anchor-x={contextPosition.x.toFixed(2)}
            data-anchor-y={contextPosition.y.toFixed(2)}
          >
            <div
              role="toolbar"
              aria-label="Selected drawing actions"
              aria-orientation="horizontal"
              className="pointer-events-auto flex items-center gap-1 rounded-tp-md border border-tp-line-strong bg-tp-surface p-1 shadow-lg"
              onKeyDown={(event) => {
                navigateToolbar(event)
                interaction.onKeyDown(event.nativeEvent)
              }}
              // This DOM sits over the chart. Stop pointer/wheel gestures during capture so neither
              // the drawing layer nor Lightweight Charts starts a pan/zoom behind a button press.
              onPointerDownCapture={(event) => event.stopPropagation()}
              onPointerMoveCapture={(event) => event.stopPropagation()}
              onPointerUpCapture={(event) => event.stopPropagation()}
              onWheelCapture={(event) => event.stopPropagation()}
              onDoubleClickCapture={(event) => event.stopPropagation()}
            >
              {TOOL_CATALOG[selectedItem.drawing.tool].supportsText ? (
                <button
                  type="button"
                  aria-label="Edit selected drawing text"
                  onClick={() => interaction.startEditText(selectedItem.drawing.id)}
                  className={IDLE_BUTTON}
                >
                  Text
                </button>
              ) : null}
              <button
                type="button"
                aria-label="Edit selected drawing style"
                onClick={() => interaction.startEditStyle(selectedItem.drawing.id)}
                className={IDLE_BUTTON}
              >
                Style
              </button>
              {selectedItem.drawing.tool === 'FIB_RETRACEMENT' ||
              selectedItem.drawing.tool === 'FIB_EXTENSION' ? (
                <button
                  type="button"
                  aria-label="Edit selected drawing Fibonacci levels"
                  onClick={() => interaction.startEditFibLevels(selectedItem.drawing.id)}
                  className={IDLE_BUTTON}
                >
                  Levels
                </button>
              ) : null}
              <button
                type="button"
                aria-label={
                  selectedItem.drawing.locked ? 'Unlock selected drawing' : 'Lock selected drawing'
                }
                aria-pressed={selectedItem.drawing.locked}
                onClick={() => interaction.toggleLocked(selectedItem.drawing.id)}
                className={IDLE_BUTTON}
              >
                {selectedItem.drawing.locked ? 'Unlock' : 'Lock'}
              </button>
              <button
                type="button"
                aria-label="Delete from selected drawing toolbar"
                onClick={interaction.deleteSelected}
                className={IDLE_BUTTON}
              >
                Delete
              </button>
              <button
                type="button"
                aria-label="Deselect drawing"
                onClick={() => interaction.select(null)}
                className={IDLE_BUTTON}
              >
                Deselect
              </button>
            </div>
          </div>,
          container,
        )
      : null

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
      {contextToolbar}
      <div
        role="toolbar"
        aria-label="Drawing tools"
        aria-orientation="horizontal"
        onKeyDown={navigateToolbar}
        className="flex flex-wrap items-center gap-1"
      >
        {compact ? (
          <>
            <div role="group" aria-label="Drawing tool categories" className="flex flex-wrap gap-1">
              {MOBILE_CATEGORIES.map((category) => (
                <button
                  key={category.label}
                  type="button"
                  aria-pressed={mobileCategory === category.label}
                  onClick={() => setMobileCategory(category.label)}
                  className={mobileCategory === category.label ? ACTIVE_BUTTON : IDLE_BUTTON}
                >
                  {category.label}
                </button>
              ))}
            </div>
            {toolButtons(
              MOBILE_CATEGORIES.find((category) => category.label === mobileCategory)?.tools ?? [],
            )}
            {mobileCategory === 'Manage' ? manageControls : null}
          </>
        ) : (
          <>
            {toolButtons(DRAWING_TOOLS)}
            {manageControls}
          </>
        )}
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

      {interaction.fibLevelsForm !== null ? (
        <FibLevelsEditor
          key={interaction.fibLevelsForm.drawingId}
          form={interaction.fibLevelsForm}
          onSubmit={interaction.submitFibLevels}
          onCancel={interaction.cancelFibLevels}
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
          <ul role="tree" aria-label="Drawings on this chart" className="mt-1 flex flex-col gap-1">
            {drawings.drawings.map((entry, index) => {
              const { drawing } = entry
              const chosen = interaction.selectedId === drawing.id
              const summary = describeDrawing(drawing, {
                formatTime: timeLabel,
                formatPrice: (price) => price,
                selected: false,
              })
              if (!onChartPriceBasis(entry.priceBasis)) {
                // M7.57: not drawn, so nothing to pick, move or restyle: only the explanation and
                // the way to remove it
                return (
                  <li
                    key={drawing.id}
                    role="treeitem"
                    aria-label={summary}
                    aria-disabled="true"
                    tabIndex={interaction.selectedId === null && index === 0 ? 0 : -1}
                    className="flex flex-wrap items-center gap-2 rounded-tp-md border border-tp-line px-2"
                  >
                    <span className="min-w-0 flex-1">{summary}</span>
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
                  role="treeitem"
                  aria-label={summary}
                  aria-selected={chosen}
                  aria-keyshortcuts="Enter Space"
                  tabIndex={chosen || (interaction.selectedId === null && index === 0) ? 0 : -1}
                  onKeyDown={(event) => onTreeItemKeyDown(event, drawing.id, chosen)}
                  className="flex flex-wrap items-center gap-2 rounded-tp-md border border-tp-line px-2"
                >
                  <span className="min-w-0 flex-1">{summary}</span>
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
                  {drawing.tool === 'FIB_RETRACEMENT' || drawing.tool === 'FIB_EXTENSION' ? (
                    <button
                      type="button"
                      onClick={() => interaction.startEditFibLevels(drawing.id)}
                      className={IDLE_BUTTON}
                    >
                      Levels
                    </button>
                  ) : null}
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
