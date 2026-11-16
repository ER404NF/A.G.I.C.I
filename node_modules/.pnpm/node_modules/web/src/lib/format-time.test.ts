import { describe, expect, it } from 'vitest'
import { formatSeconds } from './format-time'

describe('formatSeconds', () => {
  it('uses the unit a reader thinks in', () => {
    expect(formatSeconds(0.42)).toBe('0.4 s')
    expect(formatSeconds(0.949)).toBe('0.9 s')
    expect(formatSeconds(1)).toBe('1 s')
    expect(formatSeconds(42.4)).toBe('42 s')
    expect(formatSeconds(89)).toBe('89 s')
    expect(formatSeconds(90)).toBe('1.5 min')
    expect(formatSeconds(186)).toBe('3.1 min')
    expect(formatSeconds(89 * 60)).toBe('89.0 min')
    expect(formatSeconds(90 * 60)).toBe('1.5 h')
    expect(formatSeconds(47 * 3600)).toBe('47.0 h')
    expect(formatSeconds(48 * 3600)).toBe('2.0 days')
    expect(formatSeconds(86400 * 3.25)).toBe('3.3 days')
  })
})
