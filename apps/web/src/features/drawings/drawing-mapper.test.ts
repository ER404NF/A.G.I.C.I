import { describe, expect, it } from 'vitest'
import { anchorToDto, fromDto, toCreateBody, type DrawingDto } from './drawing-mapper'

const dto: DrawingDto = {
  drawing_id: 'd1',
  instrument_id: 'i1',
  drawing_type: 'TREND_LINE',
  scope: 'LAYOUT_SYMBOL',
  layout_id: 'L1',
  chart_slot_id: null,
  pane_role: 'PRICE',
  anchors: [
    { time_ns: '1768000000123456789', price: '10.5', logical_bar_key: 'k', pane_role: 'PRICE' },
    { time_ns: '1768000060000000001', price: '12', logical_bar_key: null, pane_role: 'PRICE' },
  ],
  geometry_options: { extend_right: true },
  style: { color: '#fff' },
  visibility: {
    min_timeframe_seconds: 60,
    max_timeframe_seconds: 3600,
    explicit_timeframes: null,
  },
  price_basis: 'RAW',
  text: null,
  locked: false,
  hidden: true,
  z_index: 3,
  version: 7,
  created_at: '2026-03-01T12:00:00Z',
  updated_at: '2026-03-01T12:00:00Z',
}

describe('drawing mapper (M7.80-M7.83)', () => {
  it('turns nanosecond strings into exact bigints and keeps prices as strings', () => {
    const persisted = fromDto(dto)!
    expect(persisted.drawing.anchors[0]!.timeNs).toBe(1_768_000_000_123_456_789n)
    expect(persisted.drawing.anchors[1]!.timeNs).toBe(1_768_000_060_000_000_001n)
    expect(persisted.drawing.anchors[0]!.price).toBe('10.5')
    expect(persisted.drawing).toMatchObject({
      id: 'd1',
      tool: 'TREND_LINE',
      hidden: true,
      version: 7,
      zIndex: 3,
    })
  })

  it('keeps the server-side fields the interaction model does not use', () => {
    const persisted = fromDto(dto)!
    expect(persisted).toMatchObject({
      instrumentId: 'i1',
      scope: 'LAYOUT_SYMBOL',
      layoutId: 'L1',
      priceBasis: 'RAW',
      geometryOptions: { extend_right: true },
      visibility: { minTimeframeSeconds: 60, maxTimeframeSeconds: 3600, explicitTimeframes: null },
    })
  })

  it('maps an explicit timeframe list to the drawing visibility', () => {
    const listed = fromDto({
      ...dto,
      visibility: {
        min_timeframe_seconds: null,
        max_timeframe_seconds: null,
        explicit_timeframes: [60, 300],
      },
    })!
    expect(listed.drawing.visibleTimeframes).toEqual([60, 300])
  })

  it('skips a drawing type or scope this client does not know instead of guessing', () => {
    expect(fromDto({ ...dto, drawing_type: 'ELLIOTT_WAVE' })).toBeNull()
    expect(fromDto({ ...dto, scope: 'PLANET' })).toBeNull()
  })

  it('round-trips a create body with exact strings and no pixel data', () => {
    const persisted = fromDto(dto)!
    const body = toCreateBody({
      instrumentId: persisted.instrumentId,
      drawing: persisted.drawing,
      scope: persisted.scope,
      layoutId: persisted.layoutId,
      chartSlotId: persisted.chartSlotId,
      visibility: persisted.visibility,
      geometryOptions: persisted.geometryOptions,
    })
    expect(body.anchors[0]).toEqual({
      time_ns: '1768000000123456789',
      price: '10.5',
      logical_bar_key: 'k',
      pane_role: 'PRICE',
    })
    expect(body).toMatchObject({
      drawing_type: 'TREND_LINE',
      scope: 'LAYOUT_SYMBOL',
      price_basis: 'RAW',
      visibility: {
        min_timeframe_seconds: 60,
        max_timeframe_seconds: 3600,
        explicit_timeframes: null,
      },
    })
    expect(JSON.stringify(body)).not.toMatch(/"x"|"y"|pixel/)
  })

  it('reads snap provenance off an anchor (M7.49), and defaults it to none when the server omits it', () => {
    const snapped = fromDto({
      ...dto,
      anchors: [
        { ...dto.anchors[0]!, snap_source: 'OHLC_HIGH' },
        { ...dto.anchors[1]!, snap_source: 'INDICATOR', snap_source_instance_id: 'ema-1' },
      ],
    } as DrawingDto)!
    expect(snapped.drawing.anchors[0]).toMatchObject({
      snapSource: 'OHLC_HIGH',
      snapSourceInstanceId: null,
    })
    expect(snapped.drawing.anchors[1]).toMatchObject({
      snapSource: 'INDICATOR',
      snapSourceInstanceId: 'ema-1',
    })
    const free = fromDto(dto)! // the base fixture's anchors carry no snap_source at all
    expect(free.drawing.anchors[0]!.snapSource).toBeUndefined()
  })

  it('never sends snap provenance for a FREE (or absent) anchor, but does for a real snap', () => {
    const free = anchorToDto({
      timeNs: 1n,
      logicalBarKey: null,
      price: '10',
      paneRole: 'PRICE',
    })
    expect(free).not.toHaveProperty('snap_source')
    expect(free).not.toHaveProperty('snap_source_instance_id')

    const explicitlyFree = anchorToDto({
      timeNs: 1n,
      logicalBarKey: null,
      price: '10',
      paneRole: 'PRICE',
      snapSource: 'FREE',
    })
    expect(explicitlyFree).not.toHaveProperty('snap_source')

    const snapped = anchorToDto({
      timeNs: 1n,
      logicalBarKey: null,
      price: '10',
      paneRole: 'PRICE',
      snapSource: 'OHLC_LOW',
    })
    expect(snapped).toMatchObject({ snap_source: 'OHLC_LOW' })
    expect(snapped).not.toHaveProperty('snap_source_instance_id') // null is never sent either

    const indicator = anchorToDto({
      timeNs: 1n,
      logicalBarKey: null,
      price: '10',
      paneRole: 'PRICE',
      snapSource: 'INDICATOR',
      snapSourceInstanceId: 'vwap-1',
    })
    expect(indicator).toMatchObject({ snap_source: 'INDICATOR', snap_source_instance_id: 'vwap-1' })
  })
})
