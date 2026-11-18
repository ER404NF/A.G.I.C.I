// Display formatting for fundamentals. The server sends exact decimal strings and the unit that
// came with the fact; this turns them into something readable and NEVER changes what they mean:
// the exact string stays available in the provenance view, and a value that cannot be shown
// readably falls back to the string itself rather than to a guess.

const CURRENCY = /^[A-Z]{3}$/
const PER_SHARE = /^([A-Z]{3})\/shares$/

export function unitKind(unit: string): 'currency' | 'per-share' | 'shares' | 'pure' | 'other' {
  if (CURRENCY.test(unit)) return 'currency'
  if (PER_SHARE.test(unit)) return 'per-share'
  if (unit === 'shares') return 'shares'
  if (unit === 'pure') return 'pure'
  return 'other'
}

function currencyFormatter(currency: string, compact: boolean): Intl.NumberFormat | null {
  try {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency,
      ...(compact ? { notation: 'compact', maximumFractionDigits: 2 } : {}),
    })
  } catch {
    return null // not a currency code Intl knows: show the raw value instead
  }
}

export function formatValue(value: string, unit: string): string {
  const number = Number(value)
  if (!Number.isFinite(number)) return value
  const kind = unitKind(unit)
  if (kind === 'currency') {
    return currencyFormatter(unit, true)?.format(number) ?? `${value} ${unit}`
  }
  if (kind === 'per-share') {
    const currency = PER_SHARE.exec(unit)?.[1] ?? 'USD'
    return currencyFormatter(currency, false)?.format(number) ?? `${value} ${unit}`
  }
  if (kind === 'shares') {
    return new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 }).format(
      number,
    )
  }
  if (kind === 'pure') {
    return new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(number)
  }
  return `${value} ${unit}`
}

export { formatDate, formatInstant } from '../../lib/format-time'

const REASONS: Record<string, string> = {
  MISSING_QUARTER: 'a quarter is missing',
  MISSING_INPUT: 'an input is missing',
  UNIT_MISMATCH: 'the units differ',
  PERIOD_MISMATCH: 'the periods do not line up',
  NON_POSITIVE_DENOMINATOR: 'the denominator is not positive',
  NON_POSITIVE_BASE: 'the base value is not positive',
  NOT_ADDITIVE: 'this metric cannot be added across quarters',
  INCOMPATIBLE_PERIODS: 'the periods overlap or repeat',
  CURRENCY_MISMATCH: 'the currency changed',
  CONSOLIDATION_MISMATCH: 'the consolidation scope changed',
  FISCAL_CALENDAR_TRANSITION: 'the fiscal calendar changed',
}

export function explainReason(reason: string | null): string {
  if (!reason) return 'unavailable'
  return REASONS[reason] ?? reason.toLowerCase().replaceAll('_', ' ')
}
