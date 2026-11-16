import { Check, CircleAlert, CircleSlash, Minus, WifiOff } from 'lucide-react'
import type { JSX } from 'react'
import {
  STATUS_LABELS,
  type CapabilityBadge as CapabilityBadgeData,
  type CapabilityStatus,
} from '../../services/capabilities.service'

const ICONS: Record<CapabilityStatus, typeof Check> = {
  available: Check,
  configured: Check,
  limited: CircleAlert,
  blocked: CircleSlash,
  offline: WifiOff,
}

// M2.24 / M2.26 / M2.95: a TEXT badge (no vendor logos — that would imply a
// sponsorship that does not exist). Status is always spelled out in words and
// paired with an icon, never colour alone. Never labelled "partner".
export function CapabilityBadge({ capability }: { capability: CapabilityBadgeData }): JSX.Element {
  const Icon = ICONS[capability.status] ?? Minus
  return (
    <li className="flex min-w-0 items-center gap-2 rounded-tp-md border border-tp-line bg-tp-panel px-3 py-1.5 text-sm">
      <Icon aria-hidden="true" className="h-4 w-4 shrink-0 text-tp-text-2" />
      <span className="tp-wrap font-semibold text-tp-text">{capability.display_name}</span>
      <span className="shrink-0 text-xs text-tp-text-2">{STATUS_LABELS[capability.status]}</span>
    </li>
  )
}
