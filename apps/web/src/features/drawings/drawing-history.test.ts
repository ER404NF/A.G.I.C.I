import { describe, expect, it } from 'vitest'
import type { Drawing } from './drawing.types'
import {
  applyCommand,
  cloneDrawing,
  copyToClipboard,
  createCommand,
  deleteCommand,
  DrawingHistory,
  editCommand,
  fibLevelCommand,
  MAX_UNDO,
  pasteFromClipboard,
  renderOrder,
  reorderCommand,
  revertCommand,
} from './drawing-history'

function make(id: string, zIndex = 0, extra: Partial<Drawing> = {}): Drawing {
  return {
    id,
    tool: 'HORIZONTAL_LINE',
    anchors: [{ timeNs: null, logicalBarKey: null, price: '10.5', paneRole: 'PRICE' }],
    style: { color: 'red' },
    locked: false,
    hidden: false,
    visibleTimeframes: null,
    zIndex,
    text: null,
    version: 3,
    ...extra,
  }
}

describe('commands and history (M7.72-M7.74)', () => {
  it('apply and revert are symmetrical for create, delete and edit', () => {
    const a = make('a')
    expect(applyCommand([], createCommand(a))).toEqual([a])
    expect(revertCommand([a], createCommand(a))).toEqual([])
    expect(applyCommand([a], deleteCommand(a))).toEqual([])
    expect(revertCommand([], deleteCommand(a))).toEqual([a])
    const moved = { ...a, anchors: [{ ...a.anchors[0]!, price: '11' }] }
    const move = editCommand('MOVE', a, moved)
    expect(applyCommand([a], move)).toEqual([moved])
    expect(revertCommand([moved], move)).toEqual([a])
  })

  it('undoes and redoes in order, and a new gesture clears the redo branch', () => {
    const history = new DrawingHistory()
    const a = make('a')
    const b = make('b')
    let list = applyCommand([], createCommand(a))
    history.push(createCommand(a))
    list = applyCommand(list, createCommand(b))
    history.push(createCommand(b))
    let step = history.undo(list)!
    expect(step.list.map((d) => d.id)).toEqual(['a'])
    list = step.list
    step = history.redo(list)!
    expect(step.list.map((d) => d.id).sort()).toEqual(['a', 'b'])
    history.undo(step.list)
    expect(history.redoDepth).toBe(1)
    history.push(createCommand(make('c')))
    expect(history.redoDepth).toBe(0)
    expect(new DrawingHistory().undo([])).toBeNull()
    expect(new DrawingHistory().redo([])).toBeNull()
  })

  it('is bounded to 100 commands, dropping the oldest', () => {
    const history = new DrawingHistory()
    for (let i = 0; i < MAX_UNDO + 20; i += 1) history.push(createCommand(make(`d${i}`)))
    expect(history.undoDepth).toBe(MAX_UNDO)
  })

  it('a remote edit invalidates every command touching that object, and only those', () => {
    const history = new DrawingHistory()
    const a = make('a')
    history.push(createCommand(a))
    history.push(editCommand('MOVE', a, { ...a, version: 4 }))
    history.push(createCommand(make('b')))
    history.undo([make('b'), a])
    expect(history.invalidate('a')).toBe(2)
    expect(history.undoDepth).toBe(0)
    expect(history.redoDepth).toBe(1) // the untouched b command survives
  })

  it('remaps every undo and redo entry when a recreated drawing receives a new server id', () => {
    const history = new DrawingHistory()
    const old = make('old')
    const moved = { ...old, version: 4, anchors: [{ ...old.anchors[0]!, price: '12' }] }
    history.push(createCommand(old))
    history.push(editCommand('MOVE', old, moved))
    history.undo([moved]) // MOVE is now on redo, CREATE remains on undo

    history.remapId('old', 'new')

    const undoCreate = history.undo([{ ...old, id: 'new' }])!
    expect(undoCreate.command.changes[0]).toMatchObject({ id: 'new', before: null })
    const redoCreate = history.redo(undoCreate.list)!
    expect(redoCreate.command.changes[0]?.after?.id).toBe('new')
    const redoMove = history.redo(redoCreate.list)!
    expect(redoMove.command.changes[0]).toMatchObject({ id: 'new' })
    expect(redoMove.command.changes[0]?.before?.id).toBe('new')
    expect(redoMove.command.changes[0]?.after?.id).toBe('new')
  })

  it('keeps the exact before and after Fibonacci options in one command', () => {
    const drawing = make('fib', 0, { tool: 'FIB_RETRACEMENT' })
    const before = { levels: [{ ratio: '0.618', visible: true }] }
    const after = { levels: [{ ratio: '-0.5', visible: false }] }
    const command = fibLevelCommand(drawing, { ...drawing, version: 4 }, before, after)
    expect(command.kind).toBe('FIB_LEVEL_CHANGE')
    expect(command.changes).toHaveLength(1)
    expect(command.changes[0]).toMatchObject({
      id: 'fib',
      beforeGeometryOptions: before,
      afterGeometryOptions: after,
    })
  })
})

describe('z-order (M7.78)', () => {
  const list = [make('a', 0), make('b', 1), make('c', 2)]

  function order(commands: ReturnType<typeof reorderCommand>): string[] {
    return renderOrder(commands === null ? list : applyCommand(list, commands)).map((d) => d.id)
  }

  it('moves one step or to either end and renumbers densely', () => {
    expect(order(reorderCommand(list, 'a', 'FORWARD'))).toEqual(['b', 'a', 'c'])
    expect(order(reorderCommand(list, 'c', 'BACKWARD'))).toEqual(['a', 'c', 'b'])
    expect(order(reorderCommand(list, 'a', 'FRONT'))).toEqual(['b', 'c', 'a'])
    expect(order(reorderCommand(list, 'c', 'BACK'))).toEqual(['c', 'a', 'b'])
  })

  it('is a no-op (null) at the ends and for unknown ids; one command changes several drawings', () => {
    expect(reorderCommand(list, 'c', 'FORWARD')).toBeNull()
    expect(reorderCommand(list, 'a', 'BACKWARD')).toBeNull()
    expect(reorderCommand(list, 'zzz', 'FRONT')).toBeNull()
    expect(reorderCommand(list, 'a', 'FRONT')!.changes.length).toBe(3)
  })

  it('breaks equal z-index ties by id so the order is stable', () => {
    expect(renderOrder([make('b', 5), make('a', 5)]).map((d) => d.id)).toEqual(['a', 'b'])
  })

  it('reverting a reorder restores the original numbers', () => {
    const command = reorderCommand(list, 'a', 'FRONT')!
    expect(revertCommand(applyCommand(list, command), command)).toEqual(list)
  })
})

describe('clone and clipboard (M7.76-M7.77)', () => {
  const source = make('a', 4, { locked: true, tool: 'TREND_LINE' })

  it('a clone is a new, unlocked object on top with an independent copy of its data', () => {
    const copy = cloneDrawing(source, 'new', [source, make('z', 9)])
    expect(copy).toMatchObject({ id: 'new', locked: false, zIndex: 10, version: 1 })
    copy.anchors[0]!.price = '99'
    copy.style.color = 'blue'
    expect(source.anchors[0]!.price).toBe('10.5')
    expect(source.style.color).toBe('red')
  })

  it('a clone can be shifted by a Ctrl/Cmd-drag delta', () => {
    const line = make('t', 0, {
      anchors: [{ timeNs: 5n, logicalBarKey: null, price: '1', paneRole: 'PRICE' }],
    })
    const copy = cloneDrawing(line, 'n', [line], (a) => ({ ...a, timeNs: a.timeNs! + 10n }))
    expect(copy.anchors[0]!.timeNs).toBe(15n)
  })

  it('round-trips through the clipboard, keeping bigint times exact, and drops identity', () => {
    const big = make('a', 0, {
      tool: 'TREND_LINE',
      anchors: [
        { timeNs: 1_768_000_000_123_456_789n, logicalBarKey: 'k', price: '1.5', paneRole: 'PRICE' },
        { timeNs: 1_768_000_060_000_000_001n, logicalBarKey: null, price: '2', paneRole: 'PRICE' },
      ],
      locked: true,
      text: 'note',
    })
    const text = copyToClipboard(big, 'AAPL')
    expect(text).not.toContain('"id"')
    expect(text).toContain('"schema_version":1')
    const pasted = pasteFromClipboard(text, 'AAPL')
    expect(pasted.ok).toBe(true)
    if (pasted.ok) {
      expect(pasted.drawing.anchors[0]!.timeNs).toBe(1_768_000_000_123_456_789n)
      expect(pasted.drawing.anchors[1]!.timeNs).toBe(1_768_000_060_000_000_001n)
      expect(pasted.drawing.locked).toBe(false) // a paste is never born locked
      expect(pasted.drawing.text).toBe('note')
    }
  })

  it('rejects other instruments, wrong versions and garbage', () => {
    const text = copyToClipboard(source, 'AAPL')
    expect(pasteFromClipboard(text, 'NVDA')).toEqual({ ok: false, reason: 'DIFFERENT_INSTRUMENT' })
    expect(
      pasteFromClipboard(text.replace('"schema_version":1', '"schema_version":9'), 'AAPL'),
    ).toEqual({
      ok: false,
      reason: 'UNSUPPORTED_VERSION',
    })
    expect(pasteFromClipboard('not json', 'AAPL')).toEqual({ ok: false, reason: 'INVALID' })
    expect(pasteFromClipboard('{"schema_version":1}', 'AAPL')).toEqual({
      ok: false,
      reason: 'INVALID',
    })
    expect(pasteFromClipboard('42', 'AAPL')).toEqual({ ok: false, reason: 'INVALID' })
  })
})
