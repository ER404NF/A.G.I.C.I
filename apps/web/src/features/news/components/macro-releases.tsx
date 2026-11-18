import { ChartLine } from 'lucide-react'
import { useId, useState, type JSX } from 'react'
import { EmptyState } from '../../../components/ui/empty-state'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { formatInstant } from '../../../lib/format-time'
import { safeExternalUrl } from '../../../lib/safe-url'
import {
  useMacroReleases,
  useMacroSeries,
  type MacroRelease,
  type MacroReason,
  type MacroValue,
} from '../../../services/macro.service'

// A number is shown exactly as the server sent it (a decimal as text); the unit follows it.
const UNIT_SUFFIX: Record<string, string> = {
  PERCENT: '%',
  PERCENTAGE_POINTS: ' pp',
  BASIS_POINTS: ' bp',
  INDEX_POINTS: ' index points',
  COUNT: '',
  THOUSANDS: ' thousand',
  MILLIONS: ' million',
  BILLIONS: ' billion',
  CURRENCY_USD: ' USD',
  CURRENCY_EUR: ' EUR',
  CURRENCY_TRY: ' TRY',
}

const ADJUSTMENT: Record<string, string> = {
  SA: 'seasonally adjusted',
  NSA: 'not seasonally adjusted',
  NOT_APPLICABLE: 'no seasonal adjustment applies',
  UNKNOWN: 'seasonal adjustment not stated',
}

function reasonText(reason: MacroReason, history: number, needed: number): string {
  switch (reason) {
    case 'NO_ACTUAL':
      return 'there is no actual'
    case 'NO_CONSENSUS':
      return 'no consensus is on record'
    case 'UNIT_MISMATCH':
      return 'the consensus is in another unit'
    case 'ADJUSTMENT_MISMATCH':
      return 'the consensus has another seasonal adjustment'
    case 'ADJUSTMENT_UNKNOWN':
      return 'the seasonal adjustment of one of them is not stated'
    case 'CONSENSUS_AFTER_RELEASE':
      return 'the consensus was written down only after the release'
    case 'NO_SURPRISE':
      return 'there is no surprise to standardize'
    case 'TOO_LITTLE_HISTORY':
      return history === 0
        ? `there are no earlier surprises yet (${needed} are needed)`
        : `only ${history} earlier surprise${history === 1 ? '' : 's'} of the ${needed} needed`
    case 'ZERO_DISPERSION':
      return 'the earlier surprises never varied'
  }
}

// How many earlier surprises a standardized one needs; the server's note says the same number.
const HISTORY_NEEDED = 8

function amount(value: string, unit: string): string {
  return `${value}${UNIT_SUFFIX[unit] ?? ` ${unit}`}`
}

// A surprise has a direction: +0.1 beat the consensus, -0.1 missed it, and an exact hit is just 0.
function signed(value: string): string {
  return value.startsWith('-') || Number(value) === 0 ? value : `+${value}`
}

function ValueLine({
  label,
  value,
  unit,
}: {
  label: string
  value: MacroValue | null
  unit: string
}): JSX.Element {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-tp-muted">{label}</dt>
      <dd className="text-sm text-tp-text">
        {value ? amount(value.value, unit) : <span className="text-tp-muted">not recorded</span>}
      </dd>
    </div>
  )
}

function ReleaseCard({ release }: { release: MacroRelease }): JSX.Element {
  const { actual, consensus, surprise, standardized, unit } = release
  const link = safeExternalUrl(actual.source_url)
  return (
    <li className="flex flex-col gap-2 border-b border-tp-line py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 className="font-semibold text-tp-text">{release.release_period}</h3>
        <span className="text-xs text-tp-text-2">
          released {formatInstant(release.release_time)}
        </span>
        <span className="rounded-tp-md border border-tp-line px-2 text-xs text-tp-muted">
          {ADJUSTMENT[release.seasonal_adjustment] ?? release.seasonal_adjustment}
        </span>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
        <ValueLine label="Actual" value={actual} unit={unit} />
        <ValueLine label="Previous" value={release.previous} unit={unit} />
        <ValueLine label="Revised previous" value={release.revised_previous} unit={unit} />
        <ValueLine label="Consensus" value={consensus} unit={unit} />
      </dl>
      <p className="text-sm text-tp-text">
        {surprise.value !== null ? (
          <>
            Surprise {signed(surprise.value)}
            {UNIT_SUFFIX[unit] ?? ` ${unit}`} (actual minus consensus)
          </>
        ) : (
          <>
            No surprise:{' '}
            {surprise.reason
              ? reasonText(surprise.reason, standardized.history, HISTORY_NEEDED)
              : ''}
          </>
        )}
        {'. '}
        {standardized.value !== null ? (
          <>
            Standardized {signed(standardized.value)} against {standardized.history} earlier
            surprises.
          </>
        ) : (
          <>
            No standardized surprise:{' '}
            {standardized.reason
              ? reasonText(standardized.reason, standardized.history, HISTORY_NEEDED)
              : ''}
            .
          </>
        )}
      </p>
      {consensus && (
        <p className="text-xs text-tp-muted">
          Consensus from {consensus.source_name}, taken {formatInstant(consensus.release_time)},
          written down here {formatInstant(consensus.observed_at)}.
        </p>
      )}
      <p className="text-xs text-tp-muted">
        Actual from {actual.source_name}, written down here {formatInstant(actual.observed_at)}
        {link && (
          <>
            {'; '}
            <a
              href={link}
              target="_blank"
              rel="noopener noreferrer"
              className="underline underline-offset-2"
            >
              the release
            </a>
          </>
        )}
        .
      </p>
    </li>
  )
}

// M9.23: the numbers of macro releases, newest first. The consensus is a separate source's forecast
// written by a person, and a surprise appears only when it can honestly be said; otherwise the reason
// is given in its place. Nothing here is fetched or estimated.
export function MacroReleases(): JSX.Element {
  const selectId = useId()
  const [chosen, setChosen] = useState<string | null>(null)
  const series = useMacroSeries()
  const available = series.data ?? []
  const key = chosen !== null && available.includes(chosen) ? chosen : (available[0] ?? null)
  const releases = useMacroReleases(key)

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-tp-text-2">
        What official releases said, with the consensus a person recorded before each one. A
        surprise is the actual minus that consensus and is shown only when the two can be compared;
        otherwise the reason is given. The consensus is never estimated.
      </p>
      {series.isPending && <Skeleton className="h-40 w-full" />}
      {series.isError && (
        <ErrorState
          title="Macro releases are unavailable"
          description="The series could not be loaded. Nothing was changed."
          action={
            <button
              type="button"
              onClick={() => void series.refetch()}
              className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
            >
              Try again
            </button>
          }
        />
      )}
      {series.isSuccess && available.length === 0 && (
        <EmptyState
          icon={<ChartLine aria-hidden="true" className="h-10 w-10" />}
          title="No macro values are recorded"
          description="Values appear once someone records them with “trading-platform news macro add”. Nothing is fetched or estimated."
        />
      )}
      {key !== null && (
        <>
          <div className="flex flex-col gap-1 text-sm">
            <label htmlFor={selectId} className="text-tp-muted">
              Series
            </label>
            <select
              id={selectId}
              value={key}
              onChange={(event) => setChosen(event.target.value)}
              className="tp-target max-w-full min-w-0 self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
            >
              {available.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          {releases.isPending && <Skeleton className="h-40 w-full" />}
          {releases.isError && (
            <ErrorState
              title="The releases are unavailable"
              description="The releases of this series could not be loaded. Nothing was changed."
              action={
                <button
                  type="button"
                  onClick={() => void releases.refetch()}
                  className="tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
                >
                  Try again
                </button>
              }
            />
          )}
          {releases.isSuccess && releases.data.releases.length === 0 && (
            <p className="text-sm text-tp-text-2">
              This series has no release with an actual recorded yet.
            </p>
          )}
          {releases.isSuccess && releases.data.releases.length > 0 && (
            <ul aria-label={`Releases of ${key}, newest first`} className="flex flex-col">
              {releases.data.releases.map((release) => (
                <ReleaseCard key={release.release_period} release={release} />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  )
}
