// M7.5-M7.20, M7.75, M7.100: the glue between a person and the drawings. It owns no drawing logic of
// its own: the pure reducer decides what a click, an Escape or a Delete MEANS (`drawing-interaction`),
// the pure shortcut resolver decides what a key MEANS (`drawing-shortcuts`), and this hook only
// translates DOM events into those events, performs the effects the reducer asks for (through the
// data service) and keeps the chart in step. One click is one event; one gesture is one mutation.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { acquireSystemSocket } from '../../api/shared-system-socket'
import type { DrawingsApi } from '../../services/drawings.service'
import type {
  Drawing,
  DrawingAnchor,
  DrawingStyle,
  DrawingTool,
  Point,
  PointerKind,
  Rect,
} from './drawing.types'
import {
  cloneDrawing,
  copyToClipboard,
  createCommand,
  deleteCommand,
  DrawingHistory,
  editCommand,
  fibLevelCommand,
  pasteFromClipboard,
  reorderCommand,
  type DrawingCommand,
  type ZMove,
} from './drawing-history'
import {
  DEFAULT_EXTENSION_RATIOS,
  DEFAULT_RETRACEMENT_RATIOS,
  defaultLevels,
  type FibLevel,
} from './drawing-fib'
import type { MagnetMode } from './drawing-snap'
import {
  INITIAL_STATE,
  reduce,
  type Effect,
  type InteractionEvent,
  type InteractionState,
} from './drawing-interaction'
import { buildDraft, interactionStatus } from './drawing-interaction-view'
import type { PersistedDrawing } from './drawing-mapper'
import { geometryOptionsFrom, NO_OPTIONS } from './drawing-projection'
import { resolveShortcut, type ShortcutContext } from './drawing-shortcuts'
import { decideSyncAction, parseSyncEvent } from './drawing-sync'
import { sanitizeText, describeDrawing } from './drawing-text'
import { TOOL_CATALOG } from './drawing-tools'
import { isDrawn, onChartPriceBasis, visibleOnTimeframe } from './drawing-visibility'
import type { DrawingHit, DrawingItem } from '../chart/chart-engine/lwc-drawings-primitive'

// What the interaction needs from the chart. The real chart controller satisfies it; a test passes a
// plain object.
export interface DrawingChartPort {
  // M7.47: `modifierHeld` (Ctrl/Cmd) inverts the magnet for this ONE call only — never stored, never
  // changing what a later call without it sees. A port that doesn't support the invert may ignore it.
  anchorAt(
    point: Point,
    tool: DrawingTool,
    pointerKind?: PointerKind,
    modifierHeld?: boolean,
  ): DrawingAnchor | null
  projectAnchor(anchor: DrawingAnchor): Point | null
  paneRect(): Rect
  // The chart owns the projection. Range/scale/pane changes therefore invalidate any DOM overlay
  // that is positioned from that projection, even though the persisted market coordinates did not
  // change.
  subscribeDrawingView(listener: () => void): () => void
  hitTestDrawing(point: Point, pointer?: PointerKind): DrawingHit | null
  setDrawings(items: readonly DrawingItem[]): void
  setDraftDrawing(draft: DrawingItem | null): void
  setSelectedDrawing(id: string | null): void
  setInteractive?(enabled: boolean): void
  setMagnetMode?(mode: MagnetMode): void
}

// The drag in progress, if any: which drawing, its LIVE (not yet saved) anchors, and what the
// drawing looked like before the drag (for the undo command once it commits). Kept in a ref (the
// synchronous source of truth for `perform`, which must never read a stale render) mirrored into
// state (so the chart re-renders the preview). One drag at a time.
interface DragPreview {
  id: string
  anchors: DrawingAnchor[]
  before: Drawing
  kind: 'OBJECT' | 'HANDLE'
}

// The pointer gesture currently tracked, from the moment it lands on the selected drawing's body or
// a handle. `moved` is false until the first real move commits the reducer into DRAGGING_*: a press
// that never moves is still a plain click (M7.9's own click-vs-drag distinction, one level up).
interface DragState {
  id: string
  kind: 'OBJECT' | 'HANDLE'
  handleIndex: number
  tool: DrawingTool
  before: Drawing // the full drawing as it was before the drag, for the eventual undo command
  startAnchors: DrawingAnchor[]
  startPoint: Point
  pointerKind: PointerKind
  moved: boolean
}

// A pointer that moved further than this between down and up was a pan, not a click.
export const CLICK_SLOP_PX = 4

export interface TextForm {
  mode: 'NEW' | 'EDIT'
  initial: string
}

// M7.103-M7.104: which optional groups of style fields are relevant to the drawing being styled.
// Every field is presentation-only and ALREADY applied by the renderer (`drawing-projection.ts`) and
// accepted by the server's allow-list (`validation.py`'s `STYLE_KEYS`) — this only decides which
// controls to SHOW, never which are valid to send.
export interface StyleForm {
  drawingId: string
  initial: DrawingStyle
  showFill: boolean // RECTANGLE and the three range tools paint a fill
  showText: boolean // TOOL_CATALOG[tool].supportsText
}

export interface FibLevelsForm {
  drawingId: string
  levels: FibLevel[]
  defaultRatios: readonly string[]
}

// M7.103: fill only ever paints behind a shape with an interior — a line has none.
const FILL_TOOLS: ReadonlySet<DrawingTool> = new Set([
  'RECTANGLE',
  'PRICE_RANGE',
  'DATE_RANGE',
  'DATE_PRICE_RANGE',
])

function fibLevelsToWire(levels: readonly FibLevel[]): Record<string, unknown>[] {
  return levels.map((level) => ({
    ratio: level.ratio,
    visible: level.visible,
    color_token: level.colorToken,
    line_width: level.lineWidth,
    line_style: level.lineStyle,
    label: level.label,
  }))
}

export interface DrawingInteraction {
  state: InteractionState
  statusText: string
  armedTool: DrawingTool | null
  keepDrawing: boolean
  selectedId: string | null
  selected: PersistedDrawing | null
  items: DrawingItem[] // what the chart is told to draw (visible on this timeframe and basis)
  basisHidden: PersistedDrawing[] // made on another price basis than the chart shows (M7.57)
  textForm: TextForm | null
  styleForm: StyleForm | null
  fibLevelsForm: FibLevelsForm | null
  notice: string | null
  // M7.72-M7.73: one successful user gesture is one command, including CREATE and DELETE. A
  // recreation gets a new server id; DrawingHistory remaps every command for that logical object.
  canUndo: boolean
  canRedo: boolean
  // M7.43-M7.49: OFF/WEAK/STRONG magnet snapping to the nearest bar's OHLC, applied when placing or
  // dragging a drawing (Ctrl/Cmd inverts it for one gesture, M7.47). `cycleMagnetMode` moves
  // OFF -> WEAK -> STRONG -> OFF, for one toolbar button.
  magnetMode: MagnetMode
  cycleMagnetMode(): void
  arm(tool: DrawingTool | null): void
  setKeepDrawing(value: boolean): void
  select(id: string | null): void
  deleteSelected(): void
  startEditText(id: string): void
  submitText(raw: string): void
  cancelText(): void
  // M7.103-M7.104: a plain style edit (color/width/fill/text styling), the same shape as editing text
  // — open a form seeded with the drawing's current style, submit PATCHes it, cancel discards. Unlike
  // text, there is no "new drawing needs style before it can save" case (M7.104: new drawings start at
  // the theme default), so this never gates a pending CREATE the way `submitText`'s NEW mode does.
  startEditStyle(id: string): void
  submitStyle(style: DrawingStyle): void
  cancelStyle(): void
  startEditFibLevels(id: string): void
  submitFibLevels(levels: FibLevel[]): void
  cancelFibLevels(): void
  undo(): void
  redo(): void
  // M7.76-M7.77: copy writes the selection to the clipboard, paste creates a new drawing from it,
  // and duplicate is the two combined without leaving the clipboard. `canCopy`/`canDuplicate` require a
  // selection; paste never does. None require clipboard access to be AVAILABLE — that failure surfaces
  // as a notice when actually attempted, the same way a failed save does.
  canCopy: boolean
  canDuplicate: boolean
  copySelected(): void
  pasteFromClipboard(): void
  duplicateSelected(): void
  // M7.50-M7.51, M7.78: hide/lock and z-order, applied straight to the server (no reducer state of
  // their own to keep in step). Deliberately outside undo/redo in this packet because
  // `reorderCommand` can touch several drawings in one command, and undoing a
  // partial failure across several independent saves is a correctness problem this tick does not take
  // on — see the evidence doc. Hiding the CURRENT selection also deselects it: a status line and chart
  // highlight for something now invisible would be a rough edge, not a feature.
  toggleHidden(id: string): void
  toggleLocked(id: string): void
  reorder(id: string, move: ZMove): void
  onKeyDown(event: KeyLike): void
}

export interface KeyLike {
  key: string
  ctrlKey: boolean
  metaKey: boolean
  shiftKey: boolean
  altKey: boolean
  target: EventTarget | null
  preventDefault(): void
}

const NOT_GLOBAL = { hideAll: false, lockAll: false }
const LOCKED_NOTICE = 'This drawing is locked. Unlock it to delete or change it.'
const CLIPBOARD_UNAVAILABLE_NOTICE =
  'Copying and pasting need clipboard access, which this browser or page is not offering.'
const PASTE_REASON_NOTICE: Record<
  'INVALID' | 'UNSUPPORTED_VERSION' | 'DIFFERENT_INSTRUMENT',
  string
> = {
  INVALID: 'Nothing usable is on the clipboard.',
  UNSUPPORTED_VERSION:
    'That clipboard content is from a newer version of this app and cannot be pasted here.',
  DIFFERENT_INSTRUMENT:
    'That drawing was copied from a different instrument and cannot be pasted here.',
}

function isTextInput(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  return (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement ||
    target.isContentEditable
  )
}

function pointerKindOf(event: PointerEvent): PointerKind {
  return event.pointerType === 'touch' || event.pointerType === 'pen' ? event.pointerType : 'mouse'
}

function pointerIdOf(event: PointerEvent): number {
  return Number.isInteger(event.pointerId) ? event.pointerId : 1
}

function formatTime(timeNs: bigint): string {
  return `${new Date(Number(timeNs / 1_000_000n)).toISOString().slice(0, 16).replace('T', ' ')} UTC`
}

function selectedIdOf(state: InteractionState): string | null {
  switch (state.name) {
    case 'SELECTED':
    case 'DRAGGING_OBJECT':
    case 'DRAGGING_HANDLE':
    case 'EDITING_TEXT':
      return state.id
    default:
      return null
  }
}

// M7.77: the two clipboard calls this hook needs. `navigator.clipboard` satisfies it in a real
// browser; a test passes a plain object, since jsdom has no Clipboard API of its own.
export interface ClipboardPort {
  writeText(text: string): Promise<void>
  readText(): Promise<string>
}

export interface Options {
  port: DrawingChartPort | null
  // the element that receives the pointer and key events (the chart's container)
  container: HTMLElement | null
  instrumentId: string
  drawings: DrawingsApi
  timeframeSeconds: number
  clipboard?: ClipboardPort | null
}

export function useDrawingInteraction(options: Options): DrawingInteraction {
  const { port, container, instrumentId, drawings, timeframeSeconds } = options
  // M7.87: listens on the tab's one system socket (`api/shared-system-socket.ts`), shared with the
  // live events (M9.27) and every other listener, so a chart adds no connection of its own.
  const stateRef = useRef<InteractionState>(INITIAL_STATE)
  const [state, setState] = useState<InteractionState>(INITIAL_STATE)
  const [pendingAnchors, setPendingAnchors] = useState<DrawingAnchor[] | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [styleForm, setStyleForm] = useState<StyleForm | null>(null)
  const [fibLevelsForm, setFibLevelsForm] = useState<FibLevelsForm | null>(null)
  const hoverRef = useRef<DrawingAnchor | null>(null)
  const dragPreviewRef = useRef<DragPreview | null>(null)
  const [dragPreview, setDragPreviewState] = useState<DragPreview | null>(null)
  // both writes happen together, synchronously: `perform` reads the ref (never stale), the chart
  // reads the state (reactive). Never diverge them.
  const setDragPreview = useCallback((value: DragPreview | null) => {
    dragPreviewRef.current = value
    setDragPreviewState(value)
  }, [])
  // the raw pointer gesture (hook-level, not effect-local) so a keyboard Escape can also stop a drag
  // whose pointer is still held down, not just the two DOM handlers that normally end one
  const downRef = useRef<(Point & { kind: PointerKind; pointerId: number }) | null>(null)
  const dragRef = useRef<DragState | null>(null)
  const activeTouchIdsRef = useRef(new Set<number>())
  const multiTouchRef = useRef(false)

  // M7.72-M7.73: a session-local, bounded (100-deep) undo/redo stack. Imperative, not React state.
  const historyRef = useRef(new DrawingHistory())
  const [canUndo, setCanUndo] = useState(false)
  const [canRedo, setCanRedo] = useState(false)
  const historyBusyRef = useRef(false)
  const [historyBusy, setHistoryBusy] = useState(false)
  // DrawingCommand intentionally contains domain drawings only. Recreating one also needs its
  // persistence scope/visibility/basis, retained here for this browser session after deletion.
  const persistedByIdRef = useRef(new Map<string, PersistedDrawing>())
  // Refs are never read during render (react-hooks/refs): every push/undo/redo syncs these two
  // plain state booleans right afterward, in the same event handler, instead.
  const syncHistoryState = useCallback(() => {
    setCanUndo(historyRef.current.undoDepth > 0)
    setCanRedo(historyRef.current.redoDepth > 0)
  }, [])

  // M7.43-M7.49: the persistent magnet setting, pushed to the chart whenever it changes (and once it
  // first attaches) so `port.anchorAt` snaps accordingly. Starts OFF: a magnet that moves a placement
  // without being asked is a worse surprise than one that doesn't, so this build defaults to the
  // un-surprising choice and leaves it to the person to turn on.
  const [magnetMode, setMagnetModeState] = useState<MagnetMode>('OFF')
  useEffect(() => {
    port?.setMagnetMode?.(magnetMode)
  }, [port, magnetMode])
  const cycleMagnetMode = useCallback(() => {
    setMagnetModeState((current) =>
      current === 'OFF' ? 'WEAK' : current === 'WEAK' ? 'STRONG' : 'OFF',
    )
  }, [])

  // the freshest values, for handlers that outlive a render
  // M7.77: a real browser's `navigator.clipboard` is the default; `options.clipboard` lets a test (or
  // a future non-secure-context fallback) supply its own. `undefined` from a caller falls through to
  // it; `null` (from a caller that checked and found none) is left as null, never masked.
  const clipboardPort =
    options.clipboard === undefined
      ? ((globalThis.navigator?.clipboard as ClipboardPort | undefined) ?? null)
      : options.clipboard
  const latest = useRef({ port, drawings, instrumentId, clipboard: clipboardPort })
  useEffect(() => {
    latest.current = { port, drawings, instrumentId, clipboard: clipboardPort }
    for (const entry of drawings.drawings) {
      persistedByIdRef.current.set(entry.drawing.id, entry)
    }
  })

  const recordCreate = useCallback(
    (created: PersistedDrawing) => {
      persistedByIdRef.current.set(created.drawing.id, created)
      historyRef.current.push(createCommand(created.drawing))
      syncHistoryState()
    },
    [syncHistoryState],
  )

  const recordDelete = useCallback(
    (deleted: PersistedDrawing) => {
      persistedByIdRef.current.set(deleted.drawing.id, deleted)
      historyRef.current.push(deleteCommand(deleted.drawing))
      syncHistoryState()
    },
    [syncHistoryState],
  )

  const items = useMemo<DrawingItem[]>(
    () =>
      drawings.drawings
        .filter(
          (entry) =>
            onChartPriceBasis(entry.priceBasis) &&
            isDrawn(entry.drawing, NOT_GLOBAL, timeframeSeconds) &&
            visibleOnTimeframe(entry.visibility, timeframeSeconds),
        )
        .map((entry) => {
          // while dragging, the chart shows the LIVE position, not yet the persisted one
          const dragged =
            dragPreview !== null && dragPreview.id === entry.drawing.id
              ? { ...entry.drawing, anchors: dragPreview.anchors }
              : entry.drawing
          return { drawing: dragged, options: geometryOptionsFrom(entry.geometryOptions) }
        }),
    [drawings.drawings, timeframeSeconds, dragPreview],
  )

  // M7.57: drawings made on another price basis than the chart's are not drawn and cannot be picked,
  // moved or restyled from here; the layer lists them with a badge so nothing disappears unexplained.
  const basisHidden = useMemo(
    () => drawings.drawings.filter((entry) => !onChartPriceBasis(entry.priceBasis)),
    [drawings.drawings],
  )

  const selectedId = selectedIdOf(state)
  const selected = useMemo(
    () => drawings.drawings.find((entry) => entry.drawing.id === selectedId) ?? null,
    [drawings.drawings, selectedId],
  )

  // `send` feeds the reducer and hands its effects to `perform`; `perform` (which may need to send a
  // follow-up event once a save finishes) is reached through a ref, so neither has to be defined first.
  const performRef = useRef<(effect: Effect) => void>(() => undefined)
  const send = useCallback((event: InteractionEvent) => {
    const transition = reduce(stateRef.current, event)
    stateRef.current = transition.state
    setState(transition.state)
    for (const effect of transition.effects) performRef.current(effect)
  }, [])

  // M7.87: another tab or device changed a drawing on this instrument. `parseSyncEvent` and
  // `decideSyncAction` are pure; this effect is only the wiring — building the context they need
  // from the hook's own live state and acting on whichever `SyncAction` comes back. Our OWN saves
  // echo back here too (the socket has no concept of "whose tab"), but they always arrive at or
  // below the version we already hold (we wrote it to the cache before the server could answer
  // anyone), so `decideSyncAction` ignores them on its own — nothing here special-cases "mine".
  useEffect(
    () =>
      acquireSystemSocket((envelope) => {
        // Process each envelope at the socket boundary. Storing only "lastMessage" in React state
        // loses intermediate events when a burst is batched into one render (M7.129 #162).
        const event = parseSyncEvent(envelope)
        if (event === null) return
        const { drawings: api, instrumentId: instrument } = latest.current
        const localVersions = new Map(
          api.drawings.map((entry) => [entry.drawing.id, entry.drawing.version]),
        )
        const dirty = new Set<string>()
        if (dragPreviewRef.current !== null) dirty.add(dragPreviewRef.current.id)
        const current = stateRef.current
        if (current.name === 'EDITING_TEXT') dirty.add(current.id)
        const action = decideSyncAction(event, {
          instrumentId: instrument,
          localVersions,
          dirtyDrawingIds: dirty,
        })
        switch (action.kind) {
          case 'IGNORE':
            return
          case 'REFETCH_ALL':
            api.refetchAll()
            return
          case 'REFETCH_DRAWING':
            void api.refetchOne(action.drawingId)
            if (action.invalidateUndo) {
              historyRef.current.invalidate(action.drawingId)
              syncHistoryState()
            }
            return
          case 'REMOVE_DRAWING':
            api.removeLocal(action.drawingId)
            if (action.invalidateUndo) {
              historyRef.current.invalidate(action.drawingId)
              syncHistoryState()
            }
            if (stateRef.current.name === 'SELECTED' && stateRef.current.id === action.drawingId) {
              send({ type: 'DESELECT' })
            }
            return
        }
      }),
    [send, syncHistoryState],
  )

  const perform = useCallback(
    (effect: Effect) => {
      const { port: chart, drawings: api, instrumentId: instrument } = latest.current
      switch (effect.type) {
        case 'COMMIT_DRAWING': {
          chart?.setDraftDrawing(null)
          if (effect.tool === 'TEXT') {
            // a text drawing needs its text before it can be saved (the server refuses an empty one)
            setPendingAnchors(effect.anchors)
            return
          }
          void api
            .create({
              instrumentId: instrument,
              drawing: {
                tool: effect.tool,
                anchors: effect.anchors,
                style: {},
                text: null,
                locked: false,
                hidden: false,
              },
              scope: 'GLOBAL_SYMBOL',
              layoutId: null,
              chartSlotId: null,
            })
            .then((created) => {
              if (created !== null) recordCreate(created)
              // keep-drawing stays armed for the next one; otherwise the new drawing is selected
              if (created !== null && stateRef.current.name === 'IDLE') {
                send({ type: 'SELECT', id: created.drawing.id })
              }
            })
          return
        }
        case 'DISCARD_DRAFT':
          chart?.setDraftDrawing(null)
          return
        case 'DELETE_DRAWING':
          {
            const deleted = api.drawings.find((entry) => entry.drawing.id === effect.id)
            if (deleted !== undefined) {
              void api.remove(effect.id).then((removed) => {
                if (removed) recordDelete(deleted)
              })
            }
          }
          return
        case 'COMMIT_DRAG': {
          // one drag is one save: the mid-drag preview was never persisted, only the final position
          const preview = dragPreviewRef.current
          setDragPreview(null)
          chart?.setInteractive?.(true)
          if (preview !== null && preview.id === effect.id) {
            void api.update(effect.id, { anchors: preview.anchors }).then((saved) => {
              if (saved !== null) {
                historyRef.current.push(
                  editCommand(
                    preview.kind === 'HANDLE' ? 'RESIZE' : 'MOVE',
                    preview.before,
                    saved.drawing,
                  ),
                )
              } else {
                // the save failed (a version conflict or otherwise): the drawing was already rolled
                // back to the server's real state, so any history entry for it now rests on a stale
                // assumption (M7.74) — drop it rather than let undo apply the wrong "before"
                historyRef.current.invalidate(effect.id)
              }
              syncHistoryState()
            })
          }
          return
        }
        case 'REVERT_DRAG':
          // Escape or a lost pointer: drop the live preview: nothing was ever sent, so there is
          // nothing to undo. `effect.to` is the same snapshot already showing through the cache.
          setDragPreview(null)
          chart?.setInteractive?.(true)
          return
      }
    },
    [send, setDragPreview, syncHistoryState, recordCreate, recordDelete],
  )
  useEffect(() => {
    performRef.current = perform
  }, [perform])

  // the chart shows what the app says: drawings, selection
  useEffect(() => {
    port?.setDrawings(items)
  }, [port, items])
  useEffect(() => {
    port?.setSelectedDrawing(selectedId)
  }, [port, selectedId])

  // a draft only exists while placing; leaving that state clears it
  useEffect(() => {
    if (state.name !== 'ARMED' && state.name !== 'PLACING') {
      hoverRef.current = null
      port?.setDraftDrawing(null)
    }
  }, [port, state])

  // the drawing under a selection is gone (deleted in another tab): drop the selection with it
  useEffect(() => {
    if (
      selectedId !== null &&
      selected === null &&
      !drawings.isLoading &&
      stateRef.current.name === 'SELECTED'
    ) {
      send({ type: 'DESELECT' })
    }
  }, [selectedId, selected, drawings.isLoading, send])

  const updateDraft = useCallback(
    (hover: DrawingAnchor | null) => {
      hoverRef.current = hover
      const current = stateRef.current
      if (current.name !== 'ARMED' && current.name !== 'PLACING') return
      const placed = current.name === 'PLACING' ? current.placed : []
      const draft = buildDraft(current.tool, placed, hover)
      port?.setDraftDrawing(draft === null ? null : { drawing: draft, options: NO_OPTIONS })
    },
    [port],
  )

  const handleClick = useCallback(
    (point: Point, kind: PointerKind, modifierHeld: boolean) => {
      if (port === null) return
      const current = stateRef.current
      if (current.name === 'ARMED' || current.name === 'PLACING') {
        const anchor = port.anchorAt(point, current.tool, kind, modifierHeld)
        if (anchor === null) return
        send({ type: 'PLACE', anchor })
        // the point just placed is now fixed; the preview keeps following the pointer from it
        updateDraft(anchor)
        return
      }
      if (current.name === 'EDITING_TEXT') return
      const hit = port.hitTestDrawing(point, kind)
      if (hit !== null) send({ type: 'SELECT', id: hit.id })
      else if (current.name === 'SELECTED') send({ type: 'DESELECT' })
    },
    [port, send, updateDraft],
  )

  // Stops tracking a drag from the outside: a lost pointer (pointercancel) or a keyboard Escape
  // while the pointer is still held down. If the reducer had already committed into DRAGGING_* (a
  // real move happened), it is told so it can revert; a press that never moved needed no reducer
  // event in the first place.
  const cancelActiveDrag = useCallback(() => {
    const drag = dragRef.current
    dragRef.current = null
    downRef.current = null
    if (drag !== null && drag.moved) send({ type: 'POINTER_CANCEL' })
  }, [send])

  // pointer events on the chart. Placing and dragging are mutually exclusive gestures sharing one
  // pointerdown-move-up sequence: `dragRef` (below) is only set for a press that landed on the
  // ALREADY selected drawing's body or handle (M7.9) — the first qualifying move commits the reducer
  // into DRAGGING_OBJECT/DRAGGING_HANDLE and switches pan/zoom off, so a drawing drag never also pans
  // the chart; anything else falls through to the existing click-to-place-or-select handling.
  // Both refs live at the hook level, not inside the effect, so a keyboard Escape (handled entirely
  // outside this effect) can also stop a drag that started under a pointer still held down.
  useEffect(() => {
    if (container === null || port === null) return undefined
    const local = (event: PointerEvent): Point => {
      const box = container.getBoundingClientRect()
      return { x: event.clientX - box.left, y: event.clientY - box.top }
    }

    const onDown = (event: PointerEvent): void => {
      if (event.button !== 0) return
      const kind = pointerKindOf(event)
      const pointerId = pointerIdOf(event)
      if (kind === 'touch') {
        activeTouchIdsRef.current.add(pointerId)
        if (activeTouchIdsRef.current.size > 1 && dragRef.current?.kind !== 'HANDLE') {
          // No drawing handle owns this two-finger gesture. Forget the local click/body-drag
          // interpretation and leave every event unprevented so Lightweight Charts can pinch.
          multiTouchRef.current = true
          cancelActiveDrag()
          return
        }
      }
      // A drawing handle may own one pointer. Any additional pointer is ignored locally instead of
      // replacing that owner; the chart's interactive state decides what it can do concurrently.
      if (downRef.current !== null) return
      const point = local(event)
      downRef.current = { ...point, kind, pointerId }
      dragRef.current = null
      const current = stateRef.current
      if (current.name !== 'SELECTED') return
      const hit = port.hitTestDrawing(point, downRef.current.kind)
      if (hit === null || hit.id !== current.id) return
      const target = latest.current.drawings.drawings.find(
        (entry) => entry.drawing.id === current.id,
      )
      if (target === undefined || target.drawing.locked) return
      if (hit.kind === 'HANDLE' && hit.handle !== null) {
        dragRef.current = {
          id: current.id,
          kind: 'HANDLE',
          handleIndex: hit.handle,
          tool: target.drawing.tool,
          before: target.drawing,
          startAnchors: target.drawing.anchors,
          startPoint: point,
          pointerKind: downRef.current.kind,
          moved: false,
        }
      } else if (hit.kind === 'BODY') {
        dragRef.current = {
          id: current.id,
          kind: 'OBJECT',
          handleIndex: -1,
          tool: target.drawing.tool,
          before: target.drawing,
          startAnchors: target.drawing.anchors,
          startPoint: point,
          pointerKind: downRef.current.kind,
          moved: false,
        }
      }
    }

    const onUp = (event: PointerEvent): void => {
      const kind = pointerKindOf(event)
      const pointerId = pointerIdOf(event)
      if (kind === 'touch') activeTouchIdsRef.current.delete(pointerId)
      if (multiTouchRef.current) {
        if (activeTouchIdsRef.current.size === 0) multiTouchRef.current = false
        return
      }
      if (downRef.current === null || downRef.current.pointerId !== pointerId) return
      const start = downRef.current
      downRef.current = null
      const end = local(event)
      const drag = dragRef.current
      if (drag !== null) {
        const wasDragging = drag.moved
        dragRef.current = null
        if (wasDragging) send({ type: 'DRAG_END' })
        return
      }
      if (Math.hypot(end.x - start.x, end.y - start.y) > CLICK_SLOP_PX) return // it was a pan
      handleClick(end, start.kind, event.ctrlKey || event.metaKey)
    }

    const onMove = (event: PointerEvent): void => {
      if (multiTouchRef.current) return
      if (downRef.current !== null && downRef.current.pointerId !== pointerIdOf(event)) return
      const drag = dragRef.current
      if (drag !== null) {
        const point = local(event)
        if (!drag.moved) {
          drag.moved = true
          port.setInteractive?.(false)
          send(
            drag.kind === 'HANDLE'
              ? {
                  type: 'DRAG_HANDLE_START',
                  id: drag.id,
                  handle: drag.handleIndex,
                  anchors: drag.startAnchors,
                  locked: false,
                }
              : {
                  type: 'DRAG_OBJECT_START',
                  id: drag.id,
                  anchors: drag.startAnchors,
                  locked: false,
                },
          )
        }
        const modifierHeld = event.ctrlKey || event.metaKey
        if (drag.kind === 'HANDLE') {
          const moved = port.anchorAt(point, drag.tool, drag.pointerKind, modifierHeld)
          if (moved === null) return // the chart cannot answer this frame: keep the last preview
          const anchors = drag.startAnchors.map((anchor, index) =>
            index === drag.handleIndex ? moved : anchor,
          )
          setDragPreview({ id: drag.id, anchors, before: drag.before, kind: drag.kind })
        } else {
          const dx = point.x - drag.startPoint.x
          const dy = point.y - drag.startPoint.y
          const anchors = drag.startAnchors.map((anchor) => {
            const pixel = port.projectAnchor(anchor)
            if (pixel === null) return anchor
            const moved = port.anchorAt(
              { x: pixel.x + dx, y: pixel.y + dy },
              drag.tool,
              drag.pointerKind,
              modifierHeld,
            )
            return moved ?? anchor
          })
          setDragPreview({ id: drag.id, anchors, before: drag.before, kind: drag.kind })
        }
        return
      }
      const current = stateRef.current
      if (current.name !== 'ARMED' && current.name !== 'PLACING') return
      updateDraft(
        port.anchorAt(
          local(event),
          current.tool,
          pointerKindOf(event),
          event.ctrlKey || event.metaKey,
        ),
      )
    }

    const onLeave = (): void => {
      if (stateRef.current.name === 'ARMED' || stateRef.current.name === 'PLACING') {
        updateDraft(null)
      }
    }
    const onCancel = (event: PointerEvent): void => {
      const pointerId = pointerIdOf(event)
      if (pointerKindOf(event) === 'touch') activeTouchIdsRef.current.delete(pointerId)
      if (multiTouchRef.current) {
        if (activeTouchIdsRef.current.size === 0) multiTouchRef.current = false
        return
      }
      if (downRef.current !== null && downRef.current.pointerId !== pointerId) return
      cancelActiveDrag()
    }
    // The chart deliberately leaves vertical touch drag to the page. Once a selected drawing has
    // claimed a body/handle, cancel that native scroll path or Chromium will emit pointercancel
    // before the drag can be committed. Unowned touches remain untouched for chart pan/pinch and
    // page scrolling. These listeners must be non-passive for preventDefault to take effect.
    const onOwnedTouch = (event: TouchEvent): void => {
      if (dragRef.current !== null) event.preventDefault()
    }
    container.addEventListener('pointerdown', onDown)
    container.addEventListener('pointerup', onUp)
    container.addEventListener('pointermove', onMove)
    container.addEventListener('pointerleave', onLeave)
    container.addEventListener('pointercancel', onCancel)
    container.addEventListener('touchstart', onOwnedTouch, { passive: false })
    container.addEventListener('touchmove', onOwnedTouch, { passive: false })
    return () => {
      container.removeEventListener('pointerdown', onDown)
      container.removeEventListener('pointerup', onUp)
      container.removeEventListener('pointermove', onMove)
      container.removeEventListener('pointerleave', onLeave)
      container.removeEventListener('pointercancel', onCancel)
      container.removeEventListener('touchstart', onOwnedTouch)
      container.removeEventListener('touchmove', onOwnedTouch)
    }
  }, [container, port, handleClick, updateDraft, send, setDragPreview, cancelActiveDrag])

  const arm = useCallback(
    (tool: DrawingTool | null) => {
      setNotice(null)
      setPendingAnchors(null)
      const current = stateRef.current
      // pressing the armed tool again puts it away
      const same =
        tool !== null &&
        (current.name === 'ARMED' || current.name === 'PLACING') &&
        current.tool === tool
      send({ type: 'TOOL_SWITCH', tool: same ? null : tool })
    },
    [send],
  )

  const deleteSelected = useCallback(() => {
    const current = stateRef.current
    if (current.name !== 'SELECTED') return
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === current.id)
    if (target?.drawing.locked === true) {
      setNotice(LOCKED_NOTICE)
      return
    }
    setNotice(null)
    send({ type: 'DELETE' })
  }, [send])

  // M7.76-M7.77: shared by DUPLICATE and PASTE — both end with a brand-new, server-assigned drawing.
  // Only adopts the selection once the create resolves, and only if nothing else has since moved the user into a
  // placement or text edit that a surprise reselection would derail.
  const createFromPure = useCallback(
    (drawing: Omit<Drawing, 'id' | 'zIndex' | 'version'>) => {
      void latest.current.drawings
        .create({
          instrumentId: latest.current.instrumentId,
          drawing: {
            tool: drawing.tool,
            anchors: drawing.anchors,
            style: drawing.style,
            text: drawing.text,
            locked: false,
            hidden: false,
          },
          scope: 'GLOBAL_SYMBOL',
          layoutId: null,
          chartSlotId: null,
        })
        .then((created) => {
          if (created !== null) recordCreate(created)
          const still = stateRef.current.name
          if (created !== null && (still === 'IDLE' || still === 'SELECTED')) {
            send({ type: 'SELECT', id: created.drawing.id })
          }
        })
    },
    [send, recordCreate],
  )

  const copySelected = useCallback(() => {
    const current = stateRef.current
    if (current.name !== 'SELECTED') return
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === current.id)
    if (target === undefined) return
    const clipboard = latest.current.clipboard
    if (clipboard === null) {
      setNotice(CLIPBOARD_UNAVAILABLE_NOTICE)
      return
    }
    const payload = copyToClipboard(target.drawing, latest.current.instrumentId)
    void clipboard.writeText(payload).then(
      () => setNotice(null),
      () => setNotice(CLIPBOARD_UNAVAILABLE_NOTICE),
    )
  }, [])

  const duplicateSelected = useCallback(() => {
    const current = stateRef.current
    if (current.name !== 'SELECTED') return
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === current.id)
    if (target === undefined) return
    const list = latest.current.drawings.drawings.map((entry) => entry.drawing)
    // the id here is thrown away by `createFromPure` (the server assigns the real one); any string
    // satisfies `cloneDrawing`'s signature without claiming to be a real, stored id
    setNotice(null)
    createFromPure(cloneDrawing(target.drawing, 'duplicate-pending', list))
  }, [createFromPure])

  const pasteFromClipboardNow = useCallback(() => {
    const clipboard = latest.current.clipboard
    if (clipboard === null) {
      setNotice(CLIPBOARD_UNAVAILABLE_NOTICE)
      return
    }
    void clipboard.readText().then(
      (text) => {
        const result = pasteFromClipboard(text, latest.current.instrumentId)
        if (!result.ok) {
          setNotice(PASTE_REASON_NOTICE[result.reason])
          return
        }
        setNotice(null)
        createFromPure(result.drawing)
      },
      () => setNotice(CLIPBOARD_UNAVAILABLE_NOTICE),
    )
  }, [createFromPure])

  const submitText = useCallback(
    (raw: string) => {
      const { text } = sanitizeText(raw.trim())
      const current = stateRef.current
      if (pendingAnchors !== null) {
        const anchors = pendingAnchors
        setPendingAnchors(null)
        if (text === '') return // nothing typed: the placement is dropped
        void latest.current.drawings
          .create({
            instrumentId: latest.current.instrumentId,
            drawing: { tool: 'TEXT', anchors, style: {}, text, locked: false, hidden: false },
            scope: 'GLOBAL_SYMBOL',
            layoutId: null,
            chartSlotId: null,
          })
          .then((created) => {
            if (created !== null) recordCreate(created)
            if (created !== null && stateRef.current.name === 'IDLE') {
              send({ type: 'SELECT', id: created.drawing.id })
            }
          })
        return
      }
      if (current.name === 'EDITING_TEXT') {
        const before = latest.current.drawings.drawings.find(
          (entry) => entry.drawing.id === current.id,
        )?.drawing
        send({ type: 'EDIT_TEXT_DONE' })
        void latest.current.drawings
          .update(current.id, { text: text === '' ? null : text })
          .then((saved) => {
            if (before === undefined) return
            if (saved !== null) {
              historyRef.current.push(editCommand('TEXT_CHANGE', before, saved.drawing))
            } else {
              historyRef.current.invalidate(current.id) // M7.74: a failed save, nothing to undo to
            }
            syncHistoryState()
          })
      }
    },
    [pendingAnchors, send, syncHistoryState, recordCreate],
  )

  const cancelText = useCallback(() => {
    setPendingAnchors(null)
    if (stateRef.current.name === 'EDITING_TEXT') send({ type: 'ESCAPE' })
  }, [send])

  const startEditText = useCallback(
    (id: string) => {
      const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === id)
      if (target === undefined || !TOOL_CATALOG[target.drawing.tool].supportsText) return
      if (target.drawing.locked) {
        setNotice(LOCKED_NOTICE)
        return
      }
      send({ type: 'SELECT', id })
      send({ type: 'EDIT_TEXT', id })
    },
    [send],
  )

  const startEditStyle = useCallback((id: string) => {
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === id)
    if (target === undefined) return
    if (target.drawing.locked) {
      setNotice(LOCKED_NOTICE)
      return
    }
    setNotice(null)
    setStyleForm({
      drawingId: id,
      initial: target.drawing.style,
      showFill: FILL_TOOLS.has(target.drawing.tool),
      showText: TOOL_CATALOG[target.drawing.tool].supportsText,
    })
  }, [])

  const cancelStyle = useCallback(() => setStyleForm(null), [])

  const submitStyle = useCallback(
    (style: DrawingStyle) => {
      const form = styleForm
      if (form === null) return
      setStyleForm(null)
      const before = latest.current.drawings.drawings.find(
        (entry) => entry.drawing.id === form.drawingId,
      )?.drawing
      void latest.current.drawings.update(form.drawingId, { style }).then((saved) => {
        if (before === undefined) return
        if (saved !== null) {
          historyRef.current.push(editCommand('STYLE_CHANGE', before, saved.drawing))
        } else {
          historyRef.current.invalidate(form.drawingId) // M7.74: a failed save, nothing to undo to
        }
        syncHistoryState()
      })
    },
    [styleForm, syncHistoryState],
  )

  const startEditFibLevels = useCallback((id: string) => {
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === id)
    if (
      target === undefined ||
      (target.drawing.tool !== 'FIB_RETRACEMENT' && target.drawing.tool !== 'FIB_EXTENSION')
    ) {
      return
    }
    if (target.drawing.locked) {
      setNotice(LOCKED_NOTICE)
      return
    }
    const parsed = geometryOptionsFrom(target.geometryOptions)
    const defaultRatios =
      target.drawing.tool === 'FIB_RETRACEMENT'
        ? DEFAULT_RETRACEMENT_RATIOS
        : DEFAULT_EXTENSION_RATIOS
    setNotice(null)
    setFibLevelsForm({
      drawingId: id,
      levels: parsed.levels ?? defaultLevels(defaultRatios),
      defaultRatios,
    })
  }, [])

  const cancelFibLevels = useCallback(() => setFibLevelsForm(null), [])

  const submitFibLevels = useCallback(
    (levels: FibLevel[]) => {
      const form = fibLevelsForm
      if (form === null) return
      const before = latest.current.drawings.drawings.find(
        (entry) => entry.drawing.id === form.drawingId,
      )
      if (before === undefined) {
        setFibLevelsForm(null)
        return
      }
      const nextOptions = {
        ...before.geometryOptions,
        levels: fibLevelsToWire(levels),
      }
      setFibLevelsForm(null)
      void latest.current.drawings
        .update(form.drawingId, { geometryOptions: nextOptions })
        .then((saved) => {
          if (saved !== null) {
            historyRef.current.push(
              fibLevelCommand(
                before.drawing,
                saved.drawing,
                before.geometryOptions,
                saved.geometryOptions,
              ),
            )
          } else {
            historyRef.current.invalidate(form.drawingId)
          }
          syncHistoryState()
        })
    },
    [fibLevelsForm, syncHistoryState],
  )

  // Applies one side only after each persistence mutation succeeds (M7.73). A null side is a real
  // DELETE. Recreating the other side uses the retained persistence metadata and then remaps every
  // command from the retired server id to the new one.
  const applyCommandSide = useCallback(
    async (command: DrawingCommand, side: 'before' | 'after'): Promise<boolean> => {
      const opposite = side === 'before' ? 'after' : 'before'
      for (const change of command.changes) {
        const target = change[side]
        if (target === null) {
          if (!(await latest.current.drawings.remove(change.id))) return false
          continue
        }
        if (change[opposite] === null) {
          const metadata = persistedByIdRef.current.get(change.id)
          if (metadata === undefined) return false
          let created = await latest.current.drawings.create({
            instrumentId: metadata.instrumentId,
            drawing: {
              tool: target.tool,
              anchors: target.anchors,
              style: target.style,
              text: target.text,
              locked: target.locked,
              hidden: target.hidden,
            },
            scope: metadata.scope,
            layoutId: metadata.layoutId,
            chartSlotId: metadata.chartSlotId,
            priceBasis: metadata.priceBasis,
            visibility: metadata.visibility,
            geometryOptions: metadata.geometryOptions,
          })
          if (created === null) return false
          if (created.drawing.zIndex !== target.zIndex) {
            const reordered = await latest.current.drawings.update(created.drawing.id, {
              zIndex: target.zIndex,
            })
            if (reordered === null) return false
            created = reordered
          }
          historyRef.current.remapId(change.id, created.drawing.id)
          persistedByIdRef.current.delete(change.id)
          persistedByIdRef.current.set(created.drawing.id, created)
          continue
        }
        const geometryOptions =
          side === 'before' ? change.beforeGeometryOptions : change.afterGeometryOptions
        const saved = await latest.current.drawings.update(change.id, {
          anchors: target.anchors,
          ...(geometryOptions === undefined ? {} : { geometryOptions }),
          style: target.style,
          text: target.text,
          locked: target.locked,
          hidden: target.hidden,
          zIndex: target.zIndex,
        })
        if (saved === null) return false
        persistedByIdRef.current.set(change.id, saved)
      }
      return true
    },
    [],
  )

  const toggleHidden = useCallback(
    (id: string) => {
      const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === id)
      if (target === undefined) return
      const nextHidden = !target.drawing.hidden
      void latest.current.drawings.update(id, { hidden: nextHidden })
      setNotice(null) // e.g. a stale "this drawing is locked" from an earlier blocked action
      const current = stateRef.current
      if (nextHidden && current.name === 'SELECTED' && current.id === id) {
        send({ type: 'DESELECT' })
      }
    },
    [send],
  )

  const toggleLocked = useCallback((id: string) => {
    const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === id)
    if (target === undefined) return
    void latest.current.drawings.update(id, { locked: !target.drawing.locked })
    // an unlock is exactly the action a stale "this drawing is locked" notice was asking for; a lock
    // clears the same way, so a notice from something else entirely never outlives an unrelated action
    setNotice(null)
  }, [])

  // M7.78: `reorderCommand` renumbers every drawing whose z-index actually changes (it can be more
  // than one), so its own command can carry several changes; `applyCommandSide` already knows how to
  // apply an arbitrary-length command (undo/redo needed that generality first), so it is reused
  // as-is rather than duplicated here.
  const reorder = useCallback(
    (id: string, move: ZMove) => {
      const list = latest.current.drawings.drawings.map((entry) => entry.drawing)
      const command = reorderCommand(list, id, move)
      if (command !== null) {
        void applyCommandSide(command, 'after')
        setNotice(null)
      }
    },
    [applyCommandSide],
  )

  const undo = useCallback(() => {
    if (historyBusyRef.current) return
    const list = latest.current.drawings.drawings.map((entry) => entry.drawing)
    const popped = historyRef.current.undo(list)
    syncHistoryState()
    if (popped === null) {
      setNotice('Nothing to undo.')
      return
    }
    setNotice(null)
    historyBusyRef.current = true
    setHistoryBusy(true)
    void (async () => {
      let applied = false
      try {
        applied = await applyCommandSide(popped.command, 'before')
      } finally {
        if (!applied) {
          for (const change of popped.command.changes) historyRef.current.invalidate(change.id)
        }
        historyBusyRef.current = false
        setHistoryBusy(false)
        syncHistoryState()
      }
    })()
  }, [applyCommandSide, syncHistoryState])

  const redo = useCallback(() => {
    if (historyBusyRef.current) return
    const list = latest.current.drawings.drawings.map((entry) => entry.drawing)
    const popped = historyRef.current.redo(list)
    syncHistoryState()
    if (popped === null) {
      setNotice('Nothing to redo.')
      return
    }
    setNotice(null)
    historyBusyRef.current = true
    setHistoryBusy(true)
    void (async () => {
      let applied = false
      try {
        applied = await applyCommandSide(popped.command, 'after')
      } finally {
        if (!applied) {
          for (const change of popped.command.changes) historyRef.current.invalidate(change.id)
        }
        historyBusyRef.current = false
        setHistoryBusy(false)
        syncHistoryState()
      }
    })()
  }, [applyCommandSide, syncHistoryState])

  const onKeyDown = useCallback(
    (event: KeyLike) => {
      const current = stateRef.current
      const chosen = selectedIdOf(current)
      const target = latest.current.drawings.drawings.find((entry) => entry.drawing.id === chosen)
      const context: ShortcutContext = {
        platform: /mac/i.test(globalThis.navigator?.platform ?? '') ? 'mac' : 'other',
        targetIsTextInput: isTextInput(event.target),
        hasSelection: current.name === 'SELECTED',
        selectionLocked: target?.drawing.locked === true,
        editingDrawingText: current.name === 'EDITING_TEXT' || pendingAnchors !== null,
      }
      const result = resolveShortcut(event, context)
      if (result === null) return
      switch (result.command) {
        case 'CANCEL_TEXT_EDIT':
          cancelText()
          break
        case 'CANCEL_OR_DESELECT':
          setNotice(null)
          send({ type: 'ESCAPE' }) // the reducer already reverts a drag from here; see below
          if (current.name === 'DRAGGING_OBJECT' || current.name === 'DRAGGING_HANDLE') {
            // a keyboard Escape can land while the pointer is still held down (no pointerup/cancel
            // will follow for THIS gesture): stop tracking it locally too, so a further move does
            // not resume driving a preview the reducer already abandoned
            dragRef.current = null
            downRef.current = null
          }
          break
        case 'DELETE':
          deleteSelected()
          break
        case 'REPORT_LOCKED':
          setNotice(LOCKED_NOTICE)
          break
        case 'UNDO':
          undo()
          break
        case 'REDO':
          redo()
          break
        case 'COPY':
          copySelected()
          break
        case 'PASTE':
          pasteFromClipboardNow()
          break
        case 'DUPLICATE':
          duplicateSelected()
          break
        default:
          return
      }
      if (result.preventDefault) event.preventDefault()
    },
    [
      pendingAnchors,
      cancelText,
      deleteSelected,
      send,
      undo,
      redo,
      copySelected,
      pasteFromClipboardNow,
      duplicateSelected,
    ],
  )

  // keys pressed anywhere inside the chart
  useEffect(() => {
    if (container === null) return undefined
    const handler = (event: KeyboardEvent): void => onKeyDown(event)
    container.addEventListener('keydown', handler)
    return () => container.removeEventListener('keydown', handler)
  }, [container, onKeyDown])

  const statusText = interactionStatus(
    state,
    selected === null
      ? null
      : describeDrawing(selected.drawing, { formatTime, formatPrice: (price) => price }),
  )
  const textForm: TextForm | null =
    pendingAnchors !== null
      ? { mode: 'NEW', initial: '' }
      : state.name === 'EDITING_TEXT'
        ? { mode: 'EDIT', initial: selected?.drawing.text ?? '' }
        : null
  return {
    state,
    statusText,
    armedTool: state.name === 'ARMED' || state.name === 'PLACING' ? state.tool : null,
    keepDrawing: state.keepDrawing,
    selectedId,
    selected,
    items,
    basisHidden,
    textForm,
    styleForm,
    fibLevelsForm,
    notice,
    canUndo: canUndo && !historyBusy,
    canRedo: canRedo && !historyBusy,
    magnetMode,
    cycleMagnetMode,
    canCopy: state.name === 'SELECTED',
    canDuplicate: state.name === 'SELECTED',
    arm,
    setKeepDrawing: useCallback(
      (value: boolean) => send({ type: 'SET_KEEP_DRAWING', value }),
      [send],
    ),
    select: useCallback(
      (id: string | null) => send(id === null ? { type: 'DESELECT' } : { type: 'SELECT', id }),
      [send],
    ),
    deleteSelected,
    startEditText,
    submitText,
    cancelText,
    startEditStyle,
    submitStyle,
    cancelStyle,
    startEditFibLevels,
    submitFibLevels,
    cancelFibLevels,
    undo,
    redo,
    copySelected,
    pasteFromClipboard: pasteFromClipboardNow,
    duplicateSelected,
    toggleHidden,
    toggleLocked,
    reorder,
    onKeyDown,
  }
}
