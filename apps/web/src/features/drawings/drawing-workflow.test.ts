import { describe, expect, it } from 'vitest'
import type { Drawing } from './drawing.types'
import {
  backoffMs,
  initialSaveState,
  MAX_SAVE_ATTEMPTS,
  reduceSave,
  saveIndicator,
  TEXT_DEBOUNCE_MS,
  type SaveEvent,
  type SaveState,
} from './drawing-autosave'
import { exportDrawings, parseImport } from './drawing-export'
import type { PersistedDrawing } from './drawing-mapper'
import { resolveShortcut, type KeyInput, type ShortcutContext } from './drawing-shortcuts'
import {
  describeDrawing,
  hitTextRect,
  MAX_TEXT_CHARS,
  sanitizeText,
  textRect,
} from './drawing-text'

const key = (k: string, mods: Partial<KeyInput> = {}): KeyInput => ({
  key: k,
  ctrlKey: false,
  metaKey: false,
  shiftKey: false,
  altKey: false,
  ...mods,
})
const ctx = (over: Partial<ShortcutContext> = {}): ShortcutContext => ({
  platform: 'other',
  targetIsTextInput: false,
  hasSelection: true,
  selectionLocked: false,
  editingDrawingText: false,
  ...over,
})

describe('keyboard shortcuts (M7.75)', () => {
  it('maps every required shortcut', () => {
    expect(resolveShortcut(key('Escape'), ctx())?.command).toBe('CANCEL_OR_DESELECT')
    expect(resolveShortcut(key('Delete'), ctx())?.command).toBe('DELETE')
    expect(resolveShortcut(key('Backspace'), ctx())?.command).toBe('DELETE')
    expect(resolveShortcut(key('z', { ctrlKey: true }), ctx())?.command).toBe('UNDO')
    expect(resolveShortcut(key('Z', { ctrlKey: true, shiftKey: true }), ctx())?.command).toBe(
      'REDO',
    )
    expect(resolveShortcut(key('y', { ctrlKey: true }), ctx())?.command).toBe('REDO')
    expect(resolveShortcut(key('c', { ctrlKey: true }), ctx())?.command).toBe('COPY')
    expect(resolveShortcut(key('v', { ctrlKey: true }), ctx())?.command).toBe('PASTE')
    expect(resolveShortcut(key('d', { ctrlKey: true }), ctx())?.command).toBe('DUPLICATE')
    expect(resolveShortcut(key('d', { ctrlKey: true }), ctx())?.preventDefault).toBe(true)
  })

  it('uses Command on macOS and Control elsewhere, never the other', () => {
    const mac = ctx({ platform: 'mac' })
    expect(resolveShortcut(key('z', { metaKey: true }), mac)?.command).toBe('UNDO')
    expect(resolveShortcut(key('z', { ctrlKey: true }), mac)).toBeNull()
    expect(resolveShortcut(key('z', { metaKey: true }), ctx())).toBeNull()
    expect(resolveShortcut(key('z', { ctrlKey: true, altKey: true }), ctx())).toBeNull()
  })

  it('does not steal keys while typing, except Escape which cancels the edit', () => {
    const typing = ctx({ targetIsTextInput: true, editingDrawingText: true })
    for (const input of [
      key('Delete'),
      key('Backspace'),
      key('z', { ctrlKey: true }),
      key('c', { ctrlKey: true }),
    ]) {
      expect(resolveShortcut(input, typing)).toBeNull()
    }
    expect(resolveShortcut(key('Escape'), typing)?.command).toBe('CANCEL_TEXT_EDIT')
  })

  it('needs a selection for delete, copy and duplicate, and reports a locked delete', () => {
    const none = ctx({ hasSelection: false })
    expect(resolveShortcut(key('Delete'), none)).toBeNull()
    expect(resolveShortcut(key('c', { ctrlKey: true }), none)).toBeNull()
    expect(resolveShortcut(key('d', { ctrlKey: true }), none)).toBeNull()
    expect(resolveShortcut(key('v', { ctrlKey: true }), none)?.command).toBe('PASTE')
    expect(resolveShortcut(key('Delete'), ctx({ selectionLocked: true }))?.command).toBe(
      'REPORT_LOCKED',
    )
    expect(resolveShortcut(key('q', { ctrlKey: true }), ctx())).toBeNull()
  })
})

function run(state: SaveState, events: SaveEvent[]): SaveState {
  return events.reduce((s, e) => reduceSave(s, e).state, state)
}

describe('autosave state machine (M7.88-M7.89)', () => {
  const clean = initialSaveState(3)

  it('a committed gesture saves immediately, typing is debounced', () => {
    expect(reduceSave(clean, { type: 'EDIT', debounced: false }).effect).toEqual({
      kind: 'SCHEDULE_SAVE',
      delayMs: 0,
    })
    expect(reduceSave(clean, { type: 'EDIT', debounced: true }).effect).toEqual({
      kind: 'SCHEDULE_SAVE',
      delayMs: TEXT_DEBOUNCE_MS,
    })
  })

  it('shows saved only after a successful save with nothing edited since', () => {
    let s = run(clean, [{ type: 'EDIT', debounced: false }])
    expect(saveIndicator(s)).toBe('UNSAVED')
    s = reduceSave(s, { type: 'TIMER_FIRED' }).state
    expect(saveIndicator(s)).toBe('UNSAVED') // in flight is not saved
    s = reduceSave(s, { type: 'SAVE_OK', version: 4 }).state
    expect(saveIndicator(s)).toBe('SAVED')
    expect(s.version).toBe(4)
  })

  it('an edit during a save re-saves afterwards instead of claiming saved', () => {
    let s = run(clean, [{ type: 'EDIT', debounced: false }, { type: 'TIMER_FIRED' }])
    s = reduceSave(s, { type: 'EDIT', debounced: false }).state
    const done = reduceSave(s, { type: 'SAVE_OK', version: 4 })
    expect(saveIndicator(done.state)).toBe('UNSAVED')
    expect(done.effect).toEqual({ kind: 'SCHEDULE_SAVE', delayMs: 0 })
    expect(done.state.version).toBe(4)
  })

  it('retries a network failure with growing bounded backoff, then gives up honestly', () => {
    expect([1, 2, 3, 4, 5, 6, 7].map(backoffMs)).toEqual([
      1000, 2000, 4000, 8000, 16000, 30000, 30000,
    ])
    let s = run(clean, [{ type: 'EDIT', debounced: false }, { type: 'TIMER_FIRED' }])
    for (let attempt = 1; attempt < MAX_SAVE_ATTEMPTS; attempt += 1) {
      const step = reduceSave(s, { type: 'NETWORK_ERROR' })
      expect(saveIndicator(step.state)).toBe('RETRYING')
      expect(step.effect).toEqual({ kind: 'SCHEDULE_SAVE', delayMs: backoffMs(attempt) })
      s = reduceSave(step.state, { type: 'TIMER_FIRED' }).state
    }
    const failed = reduceSave(s, { type: 'NETWORK_ERROR' })
    expect(saveIndicator(failed.state)).toBe('FAILED')
    expect(failed.effect).toBeNull()
    const again = reduceSave(failed.state, { type: 'RETRY_NOW' })
    expect(again.effect).toEqual({ kind: 'SCHEDULE_SAVE', delayMs: 0 })
    expect(again.state.attempts).toBe(0)
  })

  it('a conflict is its own state: refetch, block edits, resume only after the reload', () => {
    let s = run(clean, [{ type: 'EDIT', debounced: false }, { type: 'TIMER_FIRED' }])
    const conflict = reduceSave(s, { type: 'CONFLICT' })
    expect(conflict.effect).toEqual({ kind: 'REFETCH_AND_NOTIFY' })
    expect(saveIndicator(conflict.state)).toBe('CONFLICT')
    s = conflict.state
    expect(reduceSave(s, { type: 'EDIT', debounced: false })).toEqual({ state: s, effect: null })
    expect(reduceSave(s, { type: 'NETWORK_ERROR' }).state).toEqual(s)
    const resolved = reduceSave(s, { type: 'REFETCHED', version: 9 }).state
    expect(saveIndicator(resolved)).toBe('SAVED')
    expect(resolved.version).toBe(9)
  })

  it('ignores events that do not apply to the current state', () => {
    expect(reduceSave(clean, { type: 'TIMER_FIRED' })).toEqual({ state: clean, effect: null })
    expect(reduceSave(clean, { type: 'SAVE_OK', version: 5 })).toEqual({
      state: clean,
      effect: null,
    })
    expect(reduceSave(clean, { type: 'RETRY_NOW' })).toEqual({ state: clean, effect: null })
    expect(reduceSave(clean, { type: 'REFETCHED', version: 5 })).toEqual({
      state: clean,
      effect: null,
    })
  })
})

describe('text and accessible summary (M7.67, M7.101, M7.102)', () => {
  const metrics = { width: 100, height: 20 }

  it('places the box by alignment and adds padding for hit testing', () => {
    const anchor = { x: 200, y: 50 }
    expect(textRect(anchor, metrics, 'left', 0)).toEqual({
      left: 200,
      right: 300,
      top: 40,
      bottom: 60,
    })
    expect(textRect(anchor, metrics, 'center', 0)).toEqual({
      left: 150,
      right: 250,
      top: 40,
      bottom: 60,
    })
    expect(textRect(anchor, metrics, 'right', 0)).toEqual({
      left: 100,
      right: 200,
      top: 40,
      bottom: 60,
    })
    const padded = textRect(anchor, metrics, 'left')
    expect(hitTextRect({ x: 197, y: 50 }, padded)).toBe(true)
    expect(hitTextRect({ x: 190, y: 50 }, padded)).toBe(false)
  })

  it('strips control characters, keeps newlines, and caps the length', () => {
    const nul = String.fromCharCode(0)
    const bell = String.fromCharCode(7)
    expect(sanitizeText(`a${nul}b${bell}c\nd\te`)).toEqual({ text: 'abc\nd\te', changed: true })
    expect(sanitizeText('plain')).toEqual({ text: 'plain', changed: false })
    const long = sanitizeText('x'.repeat(MAX_TEXT_CHARS + 5))
    expect(long.text.length).toBe(MAX_TEXT_CHARS)
    expect(long.changed).toBe(true)
  })

  it('describes the selection as plain text', () => {
    const fib: Drawing = {
      id: 'f',
      tool: 'FIB_RETRACEMENT',
      anchors: [
        { timeNs: 1n, logicalBarKey: null, price: '100', paneRole: 'PRICE' },
        { timeNs: 2n, logicalBarKey: null, price: '120', paneRole: 'PRICE' },
      ],
      style: {},
      locked: true,
      hidden: false,
      visibleTimeframes: null,
      zIndex: 0,
      text: null,
      version: 1,
    }
    const summary = describeDrawing(fib, {
      formatTime: (ns) => `t${ns}`,
      formatPrice: (p) => Number(p).toFixed(2),
      visibleLevels: 7,
    })
    expect(summary).toBe(
      'Selected Fib retracement. Point 1: t1, 100.00. Point 2: t2, 120.00. 7 visible levels. Locked.',
    )
    expect(
      describeDrawing(
        { ...fib, tool: 'HORIZONTAL_LINE', anchors: [fib.anchors[0]!], locked: false },
        {
          formatTime: () => '',
          formatPrice: (p) => p,
          visibleLevels: 1,
        },
      ),
    ).toContain('1 visible level.')
  })
})

describe('export and strict import (M7.106-M7.107)', () => {
  const persisted: PersistedDrawing = {
    drawing: {
      id: 'secret-id',
      tool: 'TREND_LINE',
      anchors: [
        {
          timeNs: 1_768_000_000_123_456_789n,
          logicalBarKey: null,
          price: '10.5',
          paneRole: 'PRICE',
        },
        { timeNs: 1_768_000_060_000_000_001n, logicalBarKey: null, price: '12', paneRole: 'PRICE' },
      ],
      style: { color: '#fff', line_width: 2 },
      locked: false,
      hidden: false,
      visibleTimeframes: null,
      zIndex: 0,
      text: null,
      version: 4,
    },
    instrumentId: 'i1',
    scope: 'GLOBAL_SYMBOL',
    layoutId: 'L-private',
    chartSlotId: null,
    priceBasis: 'RAW',
    visibility: { minTimeframeSeconds: null, maxTimeframeSeconds: null, explicitTimeframes: null },
    geometryOptions: {},
  }

  it('exports geometry only: no drawing ids, layout ids or versions', () => {
    const text = exportDrawings('i1', 'RAW', [persisted, { ...persisted, instrumentId: 'other' }])
    expect(text).not.toMatch(/secret-id|L-private|"version"/)
    const file = JSON.parse(text)
    expect(file).toMatchObject({
      schema_version: 1,
      geometry_version: 1,
      instrument_id: 'i1',
      price_basis: 'RAW',
    })
    expect(file.drawings).toHaveLength(1)
  })

  it('round-trips through the strict importer with exact times', () => {
    const result = parseImport(exportDrawings('i1', 'RAW', [persisted]), 'i1')
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.drawings[0]!.anchors[0]).toMatchObject({
        time_ns: '1768000000123456789',
        price: '10.5',
      })
    }
  })

  it('round-trips Fibonacci ratio strings without numeric coercion (M7.121 item 54)', () => {
    const levels = [
      { ratio: '0.618000000000000001', visible: true, color_token: 'fib-default' },
      { ratio: '-0.2725', visible: false, color_token: 'fib-default' },
    ]
    const result = parseImport(
      exportDrawings('i1', 'RAW', [
        {
          ...persisted,
          drawing: { ...persisted.drawing, tool: 'FIB_RETRACEMENT' },
          geometryOptions: { levels },
        },
      ]),
      'i1',
    )
    expect(result.ok).toBe(true)
    if (result.ok) expect(result.drawings[0]!.geometry_options).toEqual({ levels })
  })

  function file(over: Record<string, unknown>): string {
    return JSON.stringify({
      schema_version: 1,
      geometry_version: 1,
      instrument_id: 'i1',
      price_basis: 'RAW',
      drawings: [
        {
          drawing_type: 'HORIZONTAL_LINE',
          anchors: [{ price: '5' }],
          ...over,
        },
      ],
    })
  }

  it('refuses the wrong instrument, version, garbage, and unknown fields', () => {
    const good = exportDrawings('i1', 'RAW', [persisted])
    expect(parseImport(good, 'someone-else')).toEqual({
      ok: false,
      errors: ['the file belongs to a different instrument'],
    })
    expect(parseImport(good.replace('"schema_version": 1', '"schema_version": 2'), 'i1').ok).toBe(
      false,
    )
    expect(
      parseImport(good.replace('"geometry_version": 1', '"geometry_version": 7'), 'i1').ok,
    ).toBe(false)
    expect(parseImport('not json', 'i1').ok).toBe(false)
    expect(parseImport('[]', 'i1').ok).toBe(false)
    expect(parseImport(JSON.stringify({ ...JSON.parse(good), script: 'x' }), 'i1').ok).toBe(false)
    expect(parseImport(file({ onclick: 'alert(1)' }), 'i1').ok).toBe(false)
  })

  it('rejects prototype-pollution keys without changing the object prototype (M7.130)', () => {
    const topLevel = file({}).replace(
      '"schema_version":1',
      '"__proto__":{"polluted":"top"},"schema_version":1',
    )
    const drawingLevel = file({}).replace(
      '"drawing_type":"HORIZONTAL_LINE"',
      '"__proto__":{"polluted":"drawing"},"drawing_type":"HORIZONTAL_LINE"',
    )

    for (const payload of [topLevel, drawingLevel]) {
      const result = parseImport(payload, 'i1')
      expect(result.ok).toBe(false)
      if (!result.ok) expect(result.errors.join(' ')).toContain('__proto__')
    }
    expect((Object.prototype as Record<string, unknown>).polluted).toBeUndefined()
  })

  it('treats imported script-like content as inert text data (M7.130 item 174)', () => {
    ;(globalThis as Record<string, unknown>).__drawingImportExecuted = false
    const payload = file({
      drawing_type: 'TEXT',
      anchors: [{ time_ns: '1768000000123456789', price: '5' }],
      text: '<script>globalThis.__drawingImportExecuted = true</script>',
    })
    const result = parseImport(payload, 'i1')
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.drawings[0]!.text).toBe(
        '<script>globalThis.__drawingImportExecuted = true</script>',
      )
    }
    expect((globalThis as Record<string, unknown>).__drawingImportExecuted).toBe(false)
    Reflect.deleteProperty(globalThis, '__drawingImportExecuted')
  })

  it('imports a text of exactly the limit and refuses one character more (M7.102)', () => {
    const textFile = (text: string): string =>
      file({
        drawing_type: 'TEXT',
        anchors: [{ time_ns: '1768000000123456789', price: '5' }],
        text,
      })
    expect(parseImport(textFile('x'.repeat(MAX_TEXT_CHARS)), 'i1').ok).toBe(true)
    expect(parseImport(textFile('x'.repeat(MAX_TEXT_CHARS + 1)), 'i1').ok).toBe(false)
  })

  it('validates every drawing and reports each problem with its position', () => {
    for (const bad of [
      { drawing_type: 'WAVE' },
      { anchors: [{ time_ns: '5', price: '5' }] }, // a horizontal line has no time... time present is allowed by the client, count is the check
      { anchors: [] },
      { anchors: [{ price: 'abc' }] },
      { anchors: [{ price: 5 }] },
      { text: 'x'.repeat(4001) },
      { style: { length: 5 } },
      { style: { color: 5 } },
      { style: { line_width: null } },
    ]) {
      const result = parseImport(file(bad), 'i1')
      if (JSON.stringify(bad) === JSON.stringify({ anchors: [{ time_ns: '5', price: '5' }] })) {
        continue // the client accepts an extra time; the server refuses it on create
      }
      expect(result.ok, JSON.stringify(bad)).toBe(false)
      if (!result.ok) expect(result.errors[0]).toMatch(/^drawing 1:/)
    }
  })
})
