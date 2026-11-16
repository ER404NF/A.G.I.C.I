import { useId, useMemo, useState, type JSX } from 'react'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import {
  useFilingDiff,
  useIssuerFilings,
  type DiffLine,
  type DiffMode,
  type FilingSummary,
} from '../../../services/fundamentals.service'
import { defaultPair } from '../compare-model'
import { formatDate, formatInstant, formatValue } from '../format'
import { metricInfo } from '../metric-info'

// M8.80 / M8.81: one filing's numbers against another's. The server does the arithmetic and says
// what each change is up against: a different source concept, a different unit, a different period
// length, a tag that crossed between the standard and a custom taxonomy. A bare number change
// without that context can mislead, so the context is shown with it, and a unit change is shown as
// exactly that, never as a delta.

const MODES: { value: DiffMode; label: string; hint: string }[] = [
  {
    value: 'period_over_period',
    label: 'Period over period',
    hint: "Each filing's own reporting period, side by side.",
  },
  {
    value: 'year_over_year',
    label: 'Year over year',
    hint: 'The same, for filings about a year apart.',
  },
  {
    value: 'filing_vs_previous_version',
    label: 'Same periods (restatements)',
    hint: 'What the later filing says about the periods the earlier one reported.',
  },
  {
    value: 'amendment_diff',
    label: 'Amendment against its original',
    hint: 'Needs the current filing to be an amendment.',
  },
]

function describe(filing: FilingSummary): string {
  return `${filing.form_type} filed ${filing.filed_date}${
    filing.report_period_end ? `, period ending ${filing.report_period_end}` : ''
  }`
}

function sidePeriod(side: NonNullable<DiffLine['current']>): string {
  if (side.instant_date) return `as of ${formatDate(side.instant_date)}`
  return `${formatDate(side.period_start)} to ${formatDate(side.period_end)}`
}

// One period when both sides are the same period (a restatement); both, labelled, when they differ
// (period over period), so the table never implies two different periods are the same one.
function periodLabel(line: DiffLine): string {
  const { current, previous } = line
  if (current && previous) {
    const a = sidePeriod(current)
    const b = sidePeriod(previous)
    return a === b ? a : `${a} against ${b}`
  }
  const only = current ?? previous
  return only ? sidePeriod(only) : ''
}

function formatChange(line: DiffLine): string {
  if (line.absolute_change === null) return '—'
  const unit = line.current?.unit ?? line.previous?.unit ?? ''
  const text = formatValue(line.absolute_change.replace('-', ''), unit)
  return line.absolute_change.startsWith('-') ? `-${text}` : `+${text}`
}

function formatPercent(line: DiffLine): string {
  if (line.percent_change === null) return '—'
  return `${line.percent_change.startsWith('-') ? '' : '+'}${line.percent_change}%`
}

function ContextBadges({ line }: { line: DiffLine }): JSX.Element | null {
  const badges: string[] = []
  if (line.change === 'ADDED') badges.push('only in the current filing')
  if (line.change === 'REMOVED') badges.push('only in the previous filing')
  if (line.unit_changed) badges.push('unit changed: not compared')
  if (line.concept_changed) {
    badges.push(`source concept changed (${line.previous?.concept} → ${line.current?.concept})`)
  }
  if (line.custom_standard_changed) badges.push('tag moved between standard and custom')
  if (line.period_length_changed) badges.push('period length differs')
  if (line.current?.origin === 'DERIVED' || line.previous?.origin === 'DERIVED') {
    badges.push('includes a value derived here')
  }
  if (line.flags.includes('PREVIOUS_IS_ZERO')) badges.push('previous value is zero: no percentage')
  if (badges.length === 0) return null
  return <p className="text-xs text-tp-muted">{badges.join(' · ')}</p>
}

function FilingSelect({
  label,
  value,
  filings,
  onChange,
}: {
  label: string
  value: string | null
  filings: FilingSummary[]
  onChange: (id: string) => void
}): JSX.Element {
  const id = useId()
  return (
    <div className="flex min-w-0 flex-col gap-1 text-sm">
      <label htmlFor={id} className="text-tp-muted">
        {label}
      </label>
      <select
        id={id}
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value)}
        className="tp-target max-w-full rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
      >
        {filings.map((filing) => (
          <option key={filing.filing_id} value={filing.filing_id}>
            {describe(filing)}
          </option>
        ))}
      </select>
    </div>
  )
}

function Result({
  current,
  previous,
  mode,
}: {
  current: string
  previous: string
  mode: DiffMode
}): JSX.Element {
  const query = useFilingDiff(current, previous, mode)
  if (query.isPending) return <Skeleton className="h-32 w-full" />
  if (query.isError) {
    const message = query.error instanceof Error ? query.error.message : ''
    return (
      <ErrorState
        title="These filings cannot be compared that way"
        description={message || 'Try other filings or another comparison.'}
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
    )
  }
  const diff = query.data
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-tp-text-2">
        <span className="font-semibold text-tp-text">{describe(diff.current)}</span>
        <span className="text-tp-muted"> (accepted {formatInstant(diff.current.accepted_at)})</span>
        {' against '}
        <span className="font-semibold text-tp-text">{describe(diff.previous)}</span>
        <span className="text-tp-muted">
          {' '}
          (accepted {formatInstant(diff.previous.accepted_at)})
        </span>
      </p>
      {diff.warnings.map((warning) => (
        <p
          key={warning}
          role="status"
          className="rounded-tp-md border border-tp-line-strong bg-tp-elevated p-2 text-sm text-tp-text"
        >
          {warning}
        </p>
      ))}
      {diff.lines.length === 0 ? (
        <p className="text-sm text-tp-text-2">
          There is nothing to compare: the two filings share no normalized numbers.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[34rem] border-collapse text-sm">
            <caption className="sr-only">
              Numbers in the current filing against the previous one: {diff.summary.changed}{' '}
              changed, {diff.summary.unchanged} unchanged, {diff.summary.added} added,{' '}
              {diff.summary.removed} removed.
            </caption>
            <thead>
              <tr className="text-right text-tp-muted">
                <th scope="col" className="py-1 pr-3 text-left font-semibold">
                  Metric
                </th>
                <th scope="col" className="px-2 py-1 font-semibold">
                  Current
                </th>
                <th scope="col" className="px-2 py-1 font-semibold">
                  Previous
                </th>
                <th scope="col" className="px-2 py-1 font-semibold">
                  Change
                </th>
                <th scope="col" className="px-2 py-1 font-semibold">
                  Change %
                </th>
              </tr>
            </thead>
            <tbody>
              {diff.lines.map((line, index) => (
                <tr
                  key={`${line.metric}-${line.current?.normalized_fact_id ?? line.previous?.normalized_fact_id ?? index}`}
                  className="border-t border-tp-line align-top"
                >
                  <th scope="row" className="py-1 pr-3 text-left font-normal text-tp-text">
                    {metricInfo(line.metric).label}
                    <span className="block text-xs text-tp-muted">{periodLabel(line)}</span>
                    <ContextBadges line={line} />
                  </th>
                  <td className="tp-data px-2 py-1 text-right">
                    {line.current ? formatValue(line.current.value, line.current.unit) : '—'}
                  </td>
                  <td className="tp-data px-2 py-1 text-right">
                    {line.previous ? formatValue(line.previous.value, line.previous.unit) : '—'}
                  </td>
                  <td className="tp-data px-2 py-1 text-right">{formatChange(line)}</td>
                  <td className="tp-data px-2 py-1 text-right">{formatPercent(line)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-tp-muted">{diff.note}</p>
    </div>
  )
}

export function ComparePanel({ issuerId }: { issuerId: string }): JSX.Element {
  const modeId = useId()
  const filingsQuery = useIssuerFilings(issuerId, { form: null, amendments: 'include', limit: 100 })
  const filings = useMemo(() => filingsQuery.data?.filings ?? [], [filingsQuery.data])
  const initial = useMemo(() => defaultPair(filings), [filings])
  const [pickedCurrent, setCurrent] = useState<string | null>(null)
  const [pickedPrevious, setPrevious] = useState<string | null>(null)
  const [mode, setMode] = useState<DiffMode>('period_over_period')

  if (filingsQuery.isPending) return <Skeleton className="h-24 w-full" />
  if (filingsQuery.isError) {
    return (
      <ErrorState
        title="Filings are unavailable"
        description="Try again in a moment. Nothing was changed."
        action={
          <button
            type="button"
            onClick={() => void filingsQuery.refetch()}
            className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
          >
            Try again
          </button>
        }
      />
    )
  }
  if (filings.length < 2) {
    return (
      <p className="text-sm text-tp-text-2">
        Comparing needs at least two filings. They appear once this company&apos;s SEC submissions
        have been loaded.
      </p>
    )
  }

  const current = pickedCurrent ?? initial[0]
  const previous = pickedPrevious ?? initial[1]
  const hint = MODES.find((m) => m.value === mode)?.hint

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <FilingSelect
          label="Current filing"
          value={current}
          filings={filings}
          onChange={setCurrent}
        />
        <FilingSelect
          label="Compared with"
          value={previous}
          filings={filings}
          onChange={setPrevious}
        />
        <div className="flex flex-col gap-1 text-sm">
          <label htmlFor={modeId} className="text-tp-muted">
            Comparison
          </label>
          <select
            id={modeId}
            value={mode}
            onChange={(event) => setMode(event.target.value as DiffMode)}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            {MODES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
      </div>
      {hint && <p className="text-xs text-tp-muted">{hint}</p>}
      {current !== null && previous !== null && current !== previous ? (
        <Result current={current} previous={previous} mode={mode} />
      ) : (
        <p className="text-sm text-tp-text-2">Choose two different filings to compare.</p>
      )}
    </div>
  )
}
