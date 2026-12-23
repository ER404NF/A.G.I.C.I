import { useState, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { downloadBlob } from '../../lib/download-blob'
import { formatInstant } from '../../lib/format-time'
import {
  errorText,
  fetchReport,
  useExposure,
  useShapes,
  type Evidence,
  type Exposure,
  type ExposureSite,
  type ViewChoice,
} from '../../services/exposure.service'
import { ExposureMap } from './exposure-map'
import { Panel, Problem, SELECT } from './panel'
import { EVIDENCE, MINIMUMS, OWNER_NOTES, valueLabel, valueText } from './wording'

const FIRST_ROWS = 100

export function EvidenceTag({ evidence }: { evidence: Evidence }): JSX.Element {
  return (
    <span
      title={EVIDENCE[evidence].long}
      className={`inline-block rounded-tp-sm border px-2 py-0.5 text-xs font-semibold text-tp-text ${
        evidence === 'OBSERVED' ? 'border-tp-positive' : 'border-dashed border-tp-warning'
      }`}
    >
      {EVIDENCE[evidence].short}
    </span>
  )
}

export function EventView({
  eventId,
  asOf,
  holdingsThen,
}: {
  eventId: string
  asOf: string | null
  holdingsThen: boolean
}): JSX.Element {
  const [year, setYear] = useState<number | null>(null)
  const [footprintId, setFootprintId] = useState<string | null>(null)
  const [minimum, setMinimum] = useState<number | null>(null)
  const [industry, setIndustry] = useState('')
  const [mineOnly, setMineOnly] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const choice: ViewChoice = { asOf, year, footprintId, minimum, holdingsThen }
  const query = useExposure(eventId, choice)
  const view = query.data
  const used = view?.footprints.find((f) => f.used)?.footprint_id ?? null
  const shapes = useShapes(used)

  if (query.isError)
    return (
      <ErrorState
        title="This event could not be shown"
        description={errorText(query.error)}
        action={
          <Button
            onClick={() => {
              setYear(null)
              setFootprintId(null)
              void query.refetch()
            }}
          >
            Try again
          </Button>
        }
      />
    )
  if (!view)
    return (
      <Panel title="Loading the event">
        <Skeleton className="h-64 w-full" />
      </Panel>
    )

  const sites = view.sites.filter(
    (site) =>
      (industry === '' || site.industry_code === industry) &&
      (!mineOnly || site.holding_ids.length > 0),
  )
  const minimums = MINIMUMS[view.kind]

  async function save(kind: 'report' | 'sites'): Promise<void> {
    setProblem(null)
    try {
      const name = kind === 'report' ? 'exposure-report.html' : 'exposure-sites.csv'
      downloadBlob(await fetchReport(eventId, choice, kind), name)
    } catch (error) {
      setProblem(errorText(error))
    }
  }

  return (
    <div className="flex flex-col gap-4" aria-busy={query.isFetching}>
      <Panel title={view.title}>
        <p className="flex flex-wrap items-center gap-2 text-sm text-tp-text-2">
          <EvidenceTag evidence={view.evidence} />
          <span>{EVIDENCE[view.evidence].long}</span>
        </p>
        <p className="text-sm text-tp-text-2">
          Started {formatInstant(view.started_at)}
          {view.ends_at ? `, ends ${formatInstant(view.ends_at)}` : ''}.{' '}
          {view.as_of
            ? `Shown as of ${formatInstant(view.as_of)}.`
            : 'Shown with everything saved so far.'}
        </p>
        <div className="flex flex-wrap items-end gap-3">
          {minimums && (
            <label className="flex flex-col gap-1 text-sm font-semibold text-tp-text">
              {view.kind === 'STORM' ? 'Wind' : 'Shaking'}
              <select
                className={SELECT}
                value={view.minimum ?? minimums[0]?.[0]}
                onChange={(event) => setMinimum(Number(event.target.value))}
              >
                {minimums.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="flex flex-col gap-1 text-sm font-semibold text-tp-text">
            Industry
            <select
              className={SELECT}
              value={industry}
              onChange={(event) => setIndustry(event.target.value)}
            >
              <option value="">All industries</option>
              {view.industries.map((item) => (
                <option key={item.code} value={item.code}>
                  {item.name} ({item.sites})
                </option>
              ))}
            </select>
          </label>
          {view.years.length > 0 && (
            <label className="flex flex-col gap-1 text-sm font-semibold text-tp-text">
              EPA year
              <select
                className={SELECT}
                value={view.facility_year ?? ''}
                onChange={(event) => setYear(Number(event.target.value))}
              >
                {view.years.map((item) => (
                  <option key={item.year} value={item.year} disabled={!item.available}>
                    {item.year}
                    {item.available ? '' : ' (not out yet then)'}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="tp-target inline-flex items-center gap-2 text-sm text-tp-text">
            <input
              type="checkbox"
              checked={mineOnly}
              onChange={(event) => setMineOnly(event.target.checked)}
            />
            Only my holdings
          </label>
        </div>
        <Counts view={view} />
        {used && shapes.isPending && <Skeleton className="h-64 w-full" />}
        {shapes.isError && <Problem text="The map could not be drawn. The table still works." />}
        {used && !shapes.isPending && (
          <ExposureMap key={used} view={view} shapes={shapes.data} sites={sites} />
        )}
      </Panel>

      <Panel title="Your holdings here">
        {view.holdings.length === 0 ? (
          <p className="text-sm text-tp-text">
            No site here is linked to a holding you confirmed. That does not mean you are not
            exposed.
          </p>
        ) : (
          <ul className="flex flex-col gap-2 text-sm text-tp-text">
            {view.holdings.map((holding) => (
              <li key={holding.holding_id}>
                <strong>{holding.name}</strong>: {holding.sites}{' '}
                {holding.sites === 1 ? 'site' : 'sites'}, highest{' '}
                {valueText(view.kind, holding.highest).toLowerCase()}
                {holding.known_later && (
                  <span className="text-tp-text-2">
                    . You added or matched it after the moment shown.
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        <Problem text={problem} />
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" onClick={() => void save('report')}>
            Save report
          </Button>
          <Button onClick={() => void save('sites')}>Save sites as CSV</Button>
        </div>
        <p className="text-xs text-tp-muted">
          Both files name your holdings. The report covers all industries and opens in any browser,
          where you can print it.
        </p>
      </Panel>

      <Panel title={`Affected sites (${sites.length})`}>
        <SiteTable view={view} sites={sites} />
      </Panel>

      <Panel title="Owners not linked to a holding">
        {view.unmatched_owners.length === 0 ? (
          <p className="text-sm text-tp-text">None.</p>
        ) : (
          <details>
            <summary className="tp-target flex cursor-pointer items-center text-sm text-tp-text">
              Show {view.unmatched_owners.length} owner names
            </summary>
            <ul className="ml-5 list-disc text-sm text-tp-text-2">
              {view.unmatched_owners.map((owner) => (
                <li key={owner.name}>
                  {owner.name}: {owner.sites} {owner.sites === 1 ? 'site' : 'sites'}
                </li>
              ))}
            </ul>
          </details>
        )}
      </Panel>

      <EvidencePanel view={view} choose={setFootprintId} />
    </div>
  )
}

function Counts({ view }: { view: Exposure }): JSX.Element {
  const c = view.coverage
  if (!c)
    return (
      <p role="status" className="text-sm text-tp-warning">
        {view.facility_year === null
          ? 'No list of sites could be used for this moment. Download an EPA year under Sources.'
          : 'There is no usable map of the affected area for this moment, so no site is listed.'}
      </p>
    )
  const n = (value: number): string => value.toLocaleString('en-US')
  return (
    <p role="status" className="text-sm text-tp-text">
      <strong>{n(c.sites_affected)} sites affected</strong>
      {view.kind === 'EARTHQUAKE' ? `, out of ${n(c.sites_in_mapped_area)} in the mapped area` : ''}
      . EPA {view.facility_year} lists {n(c.sites_in_year)} sites; {n(c.sites_without_location)} of
      them have no usable location. {n(c.affected_without_owner)} affected sites have no owner
      listed.
    </p>
  )
}

function SiteTable({ view, sites }: { view: Exposure; sites: ExposureSite[] }): JSX.Element {
  const [all, setAll] = useState(false)
  if (sites.length === 0) return <p className="text-sm text-tp-text">No site fits these filters.</p>
  const names = new Map(view.holdings.map((h) => [h.holding_id, h.name]))
  const shown = all ? sites : sites.slice(0, FIRST_ROWS)
  return (
    <>
      <div
        className="max-h-[560px] overflow-auto"
        tabIndex={0}
        role="region"
        aria-label="Affected sites table"
      >
        <table className="w-full text-left text-sm text-tp-text">
          <thead className="sticky top-0 bg-tp-panel text-tp-text-2">
            <tr>
              {['Site', 'Industry', valueLabel(view.kind), 'Owners (EPA)', 'Your holding'].map(
                (label) => (
                  <th key={label} scope="col" className="py-2 pr-3 font-semibold">
                    {label}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {shown.map((site) => (
              <tr key={site.facility_id} className="border-t border-tp-line align-top">
                <th scope="row" className="py-2 pr-3 font-semibold">
                  {site.name}
                  <span className="block font-normal text-tp-text-2">
                    {[site.city, site.state].filter(Boolean).join(', ')}
                  </span>
                </th>
                <td className="py-2 pr-3">{site.industry}</td>
                <td className="tp-data py-2 pr-3">{valueText(view.kind, site.value)}</td>
                <td className="py-2 pr-3">
                  {site.owners.map((owner, i) => (
                    <span key={i} className="block">
                      {owner.name} ({owner.share === null ? 'share not given' : `${owner.share}%`})
                    </span>
                  ))}
                  {site.owner_note && (
                    <span className="block text-tp-text-2">
                      Note: {OWNER_NOTES[site.owner_note] ?? site.owner_note}
                    </span>
                  )}
                </td>
                <td className="py-2">
                  {site.holding_ids.map((id) => names.get(id)).join(', ') || '–'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.length < sites.length && (
        <div>
          <Button onClick={() => setAll(true)}>Show all {sites.length} sites</Button>
        </div>
      )}
    </>
  )
}

function EvidencePanel({
  view,
  choose,
}: {
  view: Exposure
  choose: (footprintId: string) => void
}): JSX.Element {
  const parts = [
    { name: 'Event details', record: view.event_record },
    { name: 'Affected area', record: view.footprint_record },
    { name: `Sites and owners (EPA ${view.facility_year ?? '–'})`, record: view.facility_record },
  ]
  return (
    <Panel title="Evidence">
      <ul className="flex flex-col gap-2 text-sm text-tp-text">
        {parts.map(({ name, record }) => (
          <li key={name} className="flex flex-wrap items-center gap-2">
            <strong>{name}</strong>
            {record ? (
              <>
                <EvidenceTag evidence={record.evidence} />
                <span className="text-tp-text-2">
                  {record.source_updated_at
                    ? `Published ${formatInstant(record.source_updated_at)}`
                    : 'EPA does not say when it was published'}
                  . Saved here {formatInstant(record.observed_at)}.
                </span>
              </>
            ) : (
              <span className="text-tp-text-2">Nothing saved for this moment.</span>
            )}
          </li>
        ))}
      </ul>
      {view.footprints.length > 0 && (
        <>
          <h3 className="font-semibold text-tp-text">Maps of this event</h3>
          <ul className="flex flex-col gap-2 text-sm">
            {view.footprints.map((item) => (
              <li
                key={item.footprint_id}
                className="flex flex-wrap items-center gap-2 text-tp-text"
              >
                <span className="tp-wrap">
                  {item.product_id}
                  {item.product_version ? `, version ${item.product_version}` : ''}, published{' '}
                  {formatInstant(item.source_updated_at)}
                </span>
                {item.used ? (
                  <strong>In use</strong>
                ) : item.skipped_reason ? (
                  <span className="text-tp-text-2">Not saved. {item.skipped_reason}</span>
                ) : item.evidence === null ? (
                  <span className="text-tp-text-2">Did not exist yet at this moment</span>
                ) : (
                  <Button
                    aria-label={`Use the map ${item.product_id}, version ${item.product_version ?? 'unknown'}`}
                    onClick={() => choose(item.footprint_id)}
                  >
                    Use this map
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      <h3 className="font-semibold text-tp-text">Limits</h3>
      <ul className="ml-5 list-disc text-sm text-tp-text-2">
        {view.limits.map((limit) => (
          <li key={limit}>{limit}</li>
        ))}
      </ul>
    </Panel>
  )
}
