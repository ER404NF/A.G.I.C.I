import { describe, expect, it } from 'vitest'
import { formatPercent } from './format-percent'

describe('formatPercent', () => {
  it('signs a rise, shows a fall with its own minus, and keeps two decimals', () => {
    expect(formatPercent(0.0123)).toBe('+1.23%')
    expect(formatPercent(-0.05)).toBe('-5.00%')
    expect(formatPercent(1.44)).toBe('+144.00%')
    expect(formatPercent(0.1)).toBe('+10.00%')
  })

  it('shows a change too small to see as zero, never as a signed zero', () => {
    expect(formatPercent(0)).toBe('0.00%')
    expect(formatPercent(0.00004)).toBe('0.00%')
    expect(formatPercent(-0.00004)).toBe('0.00%')
    expect(formatPercent(0.0001)).toBe('+0.01%')
    expect(formatPercent(-0.0001)).toBe('-0.01%')
  })
})
