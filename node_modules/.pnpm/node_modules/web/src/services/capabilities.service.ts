import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

// M2.24 contract, generated from the backend's `PublicCapability` (M2.53) —
// never hand-typed (M1.11).
export type CapabilityBadge = components['schemas']['PublicCapability']
export type CapabilityStatus = CapabilityBadge['status']

// M2.37: exact meanings, shown verbatim on the Data Sources page. "Connected"
// is deliberately not used — it would blur all of these.
export const STATUS_LABELS: Record<CapabilityStatus, string> = {
  available: 'Available',
  configured: 'Configured',
  limited: 'Limited',
  blocked: 'Blocked',
  offline: 'Offline',
}

export const STATUS_MEANINGS: Record<CapabilityStatus, string> = {
  available: 'Source can be used without additional user configuration.',
  configured: 'Required credentials/configuration are present.',
  limited: 'Source works but has known free-tier/coverage constraints.',
  blocked: 'Source requires licensing, authorization, or another unavailable dependency.',
  offline: 'Source is configured but current health check failed.',
}

export const CATEGORY_LABELS: Record<CapabilityBadge['category'], string> = {
  market_data: 'Market data',
  filings: 'Filings',
  macro: 'Macro',
  news: 'News',
  ai: 'AI',
  broker: 'Broker',
}

async function fetchCapabilities(): Promise<CapabilityBadge[]> {
  const { data, response } = await api.GET('/api/v1/meta/capabilities')
  if (!response.ok || !data) throw new Error('capabilities unavailable')
  return data.capabilities
}

// M2.84: slow-changing metadata — 5 min stale time, no polling. M2.54: it is
// non-critical; a failure must never block the shell, so `retry` stays off and
// callers render "Data-source status unavailable".
export function useCapabilities() {
  return useQuery({
    queryKey: queryKeys.capabilities,
    queryFn: fetchCapabilities,
    staleTime: 5 * 60_000,
    retry: false,
  })
}

// M2.95: a strip shows the usable sources first, capped at 8.
export const STRIP_MAX_BADGES = 8
const STRIP_RANK: Record<CapabilityStatus, number> = {
  configured: 0,
  available: 1,
  limited: 2,
  offline: 3,
  blocked: 4,
}

export function pickStripBadges(all: CapabilityBadge[]): CapabilityBadge[] {
  return [...all]
    .filter((c) => c.category !== 'ai')
    .sort((a, b) => STRIP_RANK[a.status] - STRIP_RANK[b.status])
    .slice(0, STRIP_MAX_BADGES)
}
