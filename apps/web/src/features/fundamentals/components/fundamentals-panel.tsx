import { useId, useState, type JSX } from 'react'
import { useSearchParams } from 'react-router'
import { Tabs } from 'radix-ui'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import {
  useIssuerFundamentals,
  type FundamentalsPeriod,
} from '../../../services/fundamentals.service'
import { ComparePanel } from './compare-panel'
import { EventsTimeline } from './events-timeline'
import { FilingsList } from './filings-list'
import { OverviewTable } from './overview-table'

export interface PanelIssuer {
  issuer_id: string
  legal_name: string
  identifiers: { id_type: string; value: string }[]
}

const PERIODS: { value: FundamentalsPeriod; label: string }[] = [
  { value: 'quarterly', label: 'Quarterly' },
  { value: 'annual', label: 'Annual' },
  { value: 'ttm', label: 'TTM' },
]

function Overview({ issuerId }: { issuerId: string }): JSX.Element {
  const [period, setPeriod] = useState<FundamentalsPeriod>('quarterly')
  const [search, setSearch] = useSearchParams()
  const date = search.get('as_of') ?? ''
  const validDate =
    /^(?!0000)\d{4}-\d{2}-\d{2}$/.test(date) &&
    Number.isFinite(Date.parse(date)) &&
    new Date(date).toISOString().slice(0, 10) === date
  function selectDate(value: string) {
    const next = new URLSearchParams(search)
    if (value) next.set('as_of', value)
    else next.delete('as_of')
    setSearch(next, { replace: true, preventScrollReset: true })
  }
  const label = PERIODS.find((p) => p.value === period)?.label ?? period

  return (
    <div className="flex flex-col gap-3">
      <fieldset className="flex flex-wrap items-center gap-2">
        <legend className="sr-only">Period</legend>
        {PERIODS.map((option) => (
          <label
            key={option.value}
            className="tp-target inline-flex cursor-pointer items-center gap-2 rounded-tp-md border border-tp-line-strong bg-tp-surface px-3 text-sm text-tp-text has-[:checked]:border-tp-accent has-[:checked]:font-semibold has-[:focus-visible]:outline has-[:focus-visible]:outline-2"
          >
            <input
              type="radio"
              name="fundamentals-period"
              value={option.value}
              checked={period === option.value}
              onChange={() => setPeriod(option.value)}
              className="accent-[var(--tp-accent)]"
            />
            {option.label}
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <label className="flex flex-wrap items-center gap-2">
          As of (end of day UTC)
          <input
            type="date"
            value={validDate ? date : ''}
            onChange={(event) => selectDate(event.target.value)}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          />
        </label>
        {date && (
          <button
            type="button"
            onClick={() => selectDate('')}
            className="tp-target px-2 text-tp-accent"
          >
            Clear date
          </button>
        )}
      </div>
      {date && !validDate ? (
        <p role="alert">
          Invalid as-of date. Choose a date or clear it to view the latest fundamentals.
        </p>
      ) : (
        <OverviewResults issuerId={issuerId} period={period} label={label} date={date} />
      )}
    </div>
  )
}

function OverviewResults({
  issuerId,
  period,
  label,
  date,
}: {
  issuerId: string
  period: FundamentalsPeriod
  label: string
  date: string
}): JSX.Element {
  const query = useIssuerFundamentals(
    issuerId,
    period,
    date ? date + 'T23:59:59.999999Z' : undefined,
  )
  return (
    <div className="flex flex-col gap-3">
      {period === 'ttm' && (
        <p className="text-xs text-tp-muted">
          TTM adds the latest four quarters. It is computed here, not filed, and shows why when a
          window cannot be summed.
        </p>
      )}
      {query.isPending && <Skeleton className="h-40 w-full" />}
      {query.isError && (
        <ErrorState
          title="Fundamentals are unavailable"
          description="Try again in a moment. Nothing was changed."
          action={
            <button
              type="button"
              onClick={() => void query.refetch()}
              className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              Try again
            </button>
          }
        />
      )}
      {query.data && <OverviewTable view={query.data} periodLabel={label} asOfDate={date} />}
    </div>
  )
}

// M8.39: the fundamentals tab of an instrument. It shows what the server holds for the issuer and
// says so when it holds nothing; no number is estimated or filled in.
export function FundamentalsPanel({ issuers }: { issuers: PanelIssuer[] }): JSX.Element {
  const issuerSelectId = useId()
  const preferred =
    issuers.find((i) => i.identifiers.some((id) => id.id_type === 'SEC_CIK')) ?? issuers[0]
  const [selected, setSelected] = useState<string | null>(null)

  if (!preferred) {
    return (
      <p className="text-sm text-tp-text-2">
        No issuer is linked to this instrument, so there are no filings or fundamentals to show.
      </p>
    )
  }
  const issuer = issuers.find((i) => i.issuer_id === selected) ?? preferred
  const cik = issuer.identifiers.find((id) => id.id_type === 'SEC_CIK')?.value

  return (
    <div className="flex flex-col gap-3">
      {issuers.length > 1 ? (
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor={issuerSelectId} className="text-tp-muted">
            Issuer
          </label>
          <select
            id={issuerSelectId}
            value={issuer.issuer_id}
            onChange={(event) => setSelected(event.target.value)}
            className="tp-target max-w-sm rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            {issuers.map((option) => (
              <option key={option.issuer_id} value={option.issuer_id}>
                {option.legal_name}
              </option>
            ))}
          </select>
        </div>
      ) : (
        <p className="text-sm text-tp-text-2">
          {issuer.legal_name}
          {cik && (
            <span className="ml-2 text-tp-muted">
              SEC CIK <span className="tp-data">{cik}</span>
            </span>
          )}
        </p>
      )}
      {!cik && (
        <p role="status" className="text-sm text-tp-text-2">
          This issuer has no SEC identifier, so no SEC filings can be matched to it.
        </p>
      )}

      <Tabs.Root defaultValue="overview" className="flex flex-col gap-3">
        <Tabs.List aria-label="Fundamentals views" className="flex flex-wrap gap-1">
          {[
            ['overview', 'Overview'],
            ['filings', 'Filings'],
            ['compare', 'Compare'],
            ['events', 'Events'],
          ].map(([value, label]) => (
            <Tabs.Trigger
              key={value}
              value={value ?? ''}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 text-sm text-tp-text data-[state=active]:border-tp-accent data-[state=active]:font-semibold"
            >
              {label}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <Tabs.Content value="overview">
          <Overview issuerId={issuer.issuer_id} />
        </Tabs.Content>
        <Tabs.Content value="filings">
          <FilingsList issuerId={issuer.issuer_id} />
        </Tabs.Content>
        <Tabs.Content value="compare">
          <ComparePanel issuerId={issuer.issuer_id} />
        </Tabs.Content>
        <Tabs.Content value="events">
          <EventsTimeline issuerId={issuer.issuer_id} />
        </Tabs.Content>
      </Tabs.Root>
    </div>
  )
}
