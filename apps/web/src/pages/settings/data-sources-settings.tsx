import type { JSX } from 'react'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import {
  CATEGORY_LABELS,
  STATUS_LABELS,
  STATUS_MEANINGS,
  useCapabilities,
  type CapabilityBadge,
  type CapabilityStatus,
} from '../../services/capabilities.service'
import {
  healthLabel,
  useSourceHealth,
  type SourceHealth,
} from '../../services/instrument-master.service'
import { useSetupKeys } from '../../services/setup.service'

const LEGEND_ORDER: CapabilityStatus[] = [
  'available',
  'configured',
  'limited',
  'blocked',
  'offline',
]

// M2.36 / M2.37 / M2.114: read-only source status from
// `GET /api/v1/meta/capabilities`. Credentials are reported only as a state
// ("Configured" / "Blocked: credentials not configured"), never a value.
export function DataSourcesSettings(): JSX.Element {
  usePageTitle('Data Sources')
  const { data, isPending, isError, refetch } = useCapabilities()
  const keys = useSetupKeys()

  return (
    <section aria-labelledby="data-sources-heading" className="flex flex-col gap-6">
      <h1 id="data-sources-heading" className="text-2xl font-semibold text-tp-text">
        Data sources
      </h1>

      <div>
        <h2 className="mb-2 text-base font-semibold text-tp-text">What the statuses mean</h2>
        <dl className="grid gap-1 text-sm">
          {LEGEND_ORDER.map((status) => (
            <div key={status} className="flex flex-col gap-0.5 sm:flex-row sm:gap-3">
              <dt className="w-28 shrink-0 font-semibold text-tp-text">{STATUS_LABELS[status]}</dt>
              <dd className="text-tp-text-2">{STATUS_MEANINGS[status]}</dd>
            </div>
          ))}
        </dl>
      </div>

      {isPending && (
        <div aria-busy="true" className="flex flex-col gap-2">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-14 w-full" />
          ))}
        </div>
      )}

      {isError && (
        <ErrorState
          title="Data-source status unavailable"
          description="The rest of the app keeps working. Try again in a moment."
          action={<Button onClick={() => void refetch()}>Try again</Button>}
        />
      )}

      {data && <SourceList capabilities={data} />}

      {/* Not in the installed app: it downloads no lists.
          Below the list on purpose, and only once the list has settled: a section under a list whose
          length is not known yet is pushed down when the list arrives (measured: layout shift 0.101
          at 1440x900, e2e/layout-shift.spec.ts). */}
      {!isPending && !keys.isPending && !keys.data?.desktop && <InstrumentMasterSources />}
    </section>
  )
}

function SourceList({ capabilities }: { capabilities: CapabilityBadge[] }): JSX.Element {
  return (
    <ul className="flex flex-col gap-2">
      {capabilities.map((capability) => (
        <li key={capability.id} className="rounded-tp-lg border border-tp-line bg-tp-panel p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <span className="tp-wrap font-semibold text-tp-text">{capability.display_name}</span>
            <span className="text-sm font-semibold text-tp-text">
              {STATUS_LABELS[capability.status]}
            </span>
          </div>
          <p className="text-xs text-tp-muted">
            {CATEGORY_LABELS[capability.category]}
            {capability.mode ? ` · ${capability.mode}` : ''}
          </p>
          {(capability.limitations ?? []).length > 0 && (
            <ul className="mt-1 list-inside list-disc text-sm text-tp-text-2">
              {(capability.limitations ?? []).map((limitation) => (
                <li key={limitation}>{limitation}</li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  )
}

function formatTime(value: string | null): string {
  return value ? new Date(value).toLocaleString() : 'never'
}

// M3.15: the instrument-master reference sources. The list is local state only: a source
// that fails to refresh never blocks search, it only changes its health here.
function InstrumentMasterSources(): JSX.Element {
  const { data, isPending, isError } = useSourceHealth()
  return (
    <div>
      <h2 className="mb-2 text-base font-semibold text-tp-text">Instrument list sources</h2>
      {isPending && <Skeleton className="h-14 w-full" />}
      {isError && (
        <p className="text-sm text-tp-text-2">
          The state of the instrument list is not available right now.
        </p>
      )}
      {data && (
        <ul className="flex flex-col gap-2" aria-label="Instrument list sources">
          {data.map((source) => (
            <SourceHealthRow key={source.source_id} source={source} />
          ))}
        </ul>
      )}
    </div>
  )
}

function SourceHealthRow({ source }: { source: SourceHealth }): JSX.Element {
  return (
    <li className="rounded-tp-lg border border-tp-line bg-tp-panel p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="tp-wrap font-semibold text-tp-text">{source.source_id}</span>
        <span className="text-sm font-semibold text-tp-text">{healthLabel(source.health)}</span>
      </div>
      <p className="text-xs text-tp-muted">
        {source.mode === 'manual' ? 'Manual import' : 'Automatic refresh'}
        {source.refresh_cadence ? ` · ${source.refresh_cadence}` : ''}
      </p>
      {source.asset_scope && <p className="text-sm text-tp-text-2">{source.asset_scope}</p>}
      <dl className="mt-1 grid gap-x-4 gap-y-0.5 text-xs text-tp-text-2 sm:grid-cols-2">
        <div>
          <dt className="inline text-tp-muted">Last successful refresh: </dt>
          <dd className="inline">{formatTime(source.last_success_at)}</dd>
        </div>
        <div>
          <dt className="inline text-tp-muted">Last checked: </dt>
          <dd className="inline">{formatTime(source.last_checked_at)}</dd>
        </div>
        <div>
          <dt className="inline text-tp-muted">Records: </dt>
          <dd className="inline">{source.record_count ?? 'unknown'}</dd>
        </div>
      </dl>
      {source.last_error && (
        <p className="mt-1 text-sm text-tp-text-2">Last problem: {source.last_error}</p>
      )}
      {source.rights_note && <p className="mt-1 text-xs text-tp-muted">{source.rights_note}</p>}
      {source.last_verified === 'not verified' && (
        <p className="text-xs text-tp-muted">This source has not been tried with real data yet.</p>
      )}
    </li>
  )
}
