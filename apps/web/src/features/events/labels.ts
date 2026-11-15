import type { components } from '../../api/schema'

export type EventTypeName = components['schemas']['EventType']

// M9.20: how the closed taxonomy reads. The record is typed against the type the API publishes, so a
// type added there without a label here is a compile error, not a blank in the menu. A value the
// server sends that this app does not know is shown as sent (lower-cased, underscores as spaces),
// never hidden.
const TYPE_LABEL: Record<EventTypeName, string> = {
  REGULATORY_FILING: 'Regulatory filing',
  EARNINGS: 'Earnings',
  GUIDANCE: 'Guidance',
  DIVIDEND: 'Dividend',
  BUYBACK: 'Share buyback',
  SPLIT: 'Stock split',
  CAPITAL_RAISE: 'Capital raise',
  M_AND_A: 'Mergers and acquisitions',
  MANAGEMENT_CHANGE: 'Management change',
  LEGAL_REGULATORY: 'Legal or regulatory',
  PRODUCT: 'Product',
  CYBER_SECURITY: 'Cyber security',
  SUPPLY_CHAIN: 'Supply chain',
  CENTRAL_BANK_RATE_DECISION: 'Central bank rate decision',
  CENTRAL_BANK_MINUTES: 'Central bank minutes',
  CENTRAL_BANK_SPEECH: 'Central bank speech or testimony',
  INFLATION_RELEASE: 'Inflation release',
  LABOR_RELEASE: 'Labor release',
  GDP_RELEASE: 'GDP release',
  OTHER_MACRO_RELEASE: 'Other macro release',
  GEOPOLITICAL: 'Geopolitical',
  SANCTIONS_TRADE_POLICY: 'Sanctions and trade policy',
  ENERGY_COMMODITY: 'Energy and commodities',
  CREDIT_RATING: 'Credit rating',
  ANALYST_ACTION: 'Analyst action',
  GENERAL_COMPANY_NEWS: 'General company news',
  OTHER: 'Other',
}

// in the taxonomy's own order
export const EVENT_TYPE_OPTIONS = Object.keys(TYPE_LABEL) as EventTypeName[]

export function eventTypeLabel(type: string): string {
  const known = (TYPE_LABEL as Record<string, string | undefined>)[type]
  if (known) return known
  const words = type.toLowerCase().replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

// How the event was tied to a company or instrument, strongest first (M9.19).
export const METHOD_LABEL: Record<string, string> = {
  EXPLICIT_SOURCE_ID: 'an identifier in the source itself',
  CANONICAL_REGISTRY: 'this app’s own company records',
  ALIAS_REGISTRY: 'a registered name found in the text',
  CONTEXT_QUALIFIED_SYMBOL: 'a symbol with its market named',
  NER_CANDIDATE: 'a name found in the text, not yet reviewed',
  MANUAL_REVIEW: 'checked by a person',
}

// How the event came to be believed. A category, never a score (M9.32).
export const CONFIDENCE_LABEL: Record<string, string> = {
  STRUCTURED_PRIMARY: 'Structured data from the primary source',
  REPORTED: 'Reported by a publisher',
  INFERRED: 'Inferred by this app',
}
