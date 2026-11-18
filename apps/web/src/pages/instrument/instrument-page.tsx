import { TriangleAlert } from 'lucide-react'
import type { JSX, ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { PriceChart } from '../../features/chart/components/price-chart'
import { InstrumentEventsPanel } from '../../features/events/components/instrument-events-panel'
import { FundamentalsPanel } from '../../features/fundamentals/components/fundamentals-panel'
import { EmptyState } from '../../components/ui/empty-state'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { ROUTES } from '../../router/routes'
import {
  isNotFound,
  LIFECYCLE_WARNINGS,
  useInstrumentDetail,
  type InstrumentDetail,
} from '../../services/instrument.service'
import { SaveToWatchlist } from './save-to-watchlist'

// M3.11.7: instrument identity from the local instrument master. Identity and
// availability facts, and the M5 price chart, which draws only what the server reports and says so
// when it has nothing (no price, change, indicator or P/L is ever invented, M2.55).
export function InstrumentPage(): JSX.Element {
  const { instrumentId = '' } = useParams()
  const query = useInstrumentDetail(instrumentId)
  usePageTitle(query.data?.symbol ?? 'Instrument')

  if (query.isPending) {
    return (
      <div aria-busy="true" className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
        <h1 className="sr-only">Loading instrument</h1>
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-5 w-72" />
        <Skeleton className="h-40 w-full" />
      </div>
    )
  }

  if (query.isError) {
    return (
      <div className="p-6">
        <h1 className="sr-only">Instrument</h1>
        {isNotFound(query.error) ? (
          <EmptyState
            title="Instrument not found"
            description="It is not in your instrument master. Search for it again."
            primaryAction={<BackLink />}
          />
        ) : (
          <ErrorState
            title="Instrument details are unavailable"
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
      </div>
    )
  }

  return <Details detail={query.data} />
}

function BackLink(): JSX.Element {
  return (
    <Link
      to={ROUTES.app}
      className="tp-target inline-flex items-center rounded-tp-md bg-tp-accent px-4 font-semibold text-tp-on-accent"
    >
      Back to workspace
    </Link>
  )
}

function humanize(value: string): string {
  return value.replaceAll('_', ' ').toLowerCase()
}

function Section({ title, children }: { title: string; children: ReactNode }): JSX.Element {
  const id = `sec-${title.toLowerCase().replaceAll(/[^a-z]+/g, '-')}`
  return (
    <section aria-labelledby={id} className="rounded-tp-lg border border-tp-line bg-tp-panel p-4">
      <h2 id={id} className="mb-2 text-base font-semibold text-tp-text">
        {title}
      </h2>
      {children}
    </section>
  )
}

function Row({ label, value }: { label: string; value: ReactNode }): JSX.Element {
  return (
    <div className="flex flex-wrap gap-x-3 py-1 text-sm">
      <dt className="w-40 shrink-0 text-tp-muted">{label}</dt>
      <dd className="tp-wrap min-w-0 flex-1 text-tp-text">{value}</dd>
    </div>
  )
}

function Details({ detail }: { detail: InstrumentDetail }): JSX.Element {
  const former = detail.aliases.filter((a) => a.alias_type === 'FORMER_SYMBOL')
  const current = detail.aliases.filter((a) => a.alias_type !== 'FORMER_SYMBOL')

  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="tp-data tp-wrap text-2xl font-semibold text-tp-text">{detail.symbol}</h1>
          <p className="tp-wrap text-tp-text-2">{detail.name}</p>
          <p className="mt-1 text-sm text-tp-muted">
            {humanize(detail.instrument_type)}
            {detail.venue?.mic ? ` · ${detail.venue.mic}` : ''}
            {detail.venue?.name && detail.venue.name !== detail.venue.mic
              ? ` (${detail.venue.name})`
              : ''}
            {' · '}
            {humanize(detail.status)}
          </p>
        </div>
        <SaveToWatchlist instrumentId={detail.instrument_id} symbol={detail.symbol} />
      </header>

      {detail.redirected_from && (
        <p role="status" className="rounded-tp-md border border-tp-line bg-tp-elevated p-3 text-sm">
          The instrument you opened was merged into this one, so you are seeing the current record.
        </p>
      )}

      {detail.warnings.map((code) => (
        <p
          key={code}
          role="status"
          className="flex items-start gap-2 rounded-tp-md border border-tp-line-strong bg-tp-elevated p-3 text-sm text-tp-text"
        >
          <TriangleAlert aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{LIFECYCLE_WARNINGS[code] ?? code}</span>
        </p>
      ))}

      <Section title="Market data">
        <PriceChart instrumentId={detail.instrument_id} symbol={detail.symbol} />
      </Section>

      <Section title="Fundamentals">
        <FundamentalsPanel issuers={detail.issuers} />
      </Section>

      <Section title="News and events">
        <InstrumentEventsPanel instrumentId={detail.instrument_id} />
      </Section>

      <Section title="Identity">
        <dl>
          <Row label="Symbol" value={detail.symbol} />
          <Row label="Name" value={detail.name} />
          <Row label="Type" value={humanize(detail.instrument_type)} />
          <Row label="Status" value={humanize(detail.status)} />
          {detail.venue && (
            <Row
              label="Market"
              value={`${detail.venue.name}${detail.venue.mic ? ` (${detail.venue.mic})` : ''}${
                detail.venue.country_code ? ` · ${detail.venue.country_code}` : ''
              }`}
            />
          )}
          {detail.currency && <Row label="Currency" value={detail.currency} />}
        </dl>
      </Section>

      {(current.length > 0 || former.length > 0) && (
        <Section title="Symbols">
          <ul className="text-sm">
            {current.map((alias) => (
              <li key={`${alias.alias_type}-${alias.value}`} className="py-0.5">
                <span className="tp-data font-semibold">{alias.value}</span>{' '}
                <span className="text-tp-muted">
                  {humanize(alias.alias_type)}
                  {alias.is_primary ? ' · primary' : ''}
                </span>
              </li>
            ))}
            {former.map((alias) => (
              <li key={`former-${alias.value}`} className="py-0.5">
                <span className="tp-data font-semibold">{alias.value}</span>{' '}
                <span className="text-tp-muted">
                  formerly used
                  {alias.valid_to ? ` until ${alias.valid_to}` : ''}
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}

      {(detail.identifiers.length > 0 || detail.issuers.length > 0) && (
        <Section title="Identifiers and issuer">
          <dl>
            {detail.identifiers.map((id) => (
              <Row
                key={`${id.id_type}-${id.value}`}
                label={humanize(id.id_type)}
                value={
                  <>
                    <span className="tp-data">{id.value}</span>{' '}
                    <span className="text-tp-muted">from {id.source_id}</span>
                  </>
                }
              />
            ))}
            {detail.issuers.map((issuer) => (
              <Row
                key={issuer.issuer_id}
                label="Issuer"
                value={
                  <>
                    {issuer.legal_name}
                    {issuer.identifiers.map((id) => (
                      <span key={`${id.id_type}-${id.value}`} className="ml-2 text-tp-muted">
                        {humanize(id.id_type)} <span className="tp-data">{id.value}</span>
                      </span>
                    ))}
                  </>
                }
              />
            ))}
          </dl>
        </Section>
      )}

      <Section title="Data availability">
        {detail.providers.length === 0 ? (
          <p className="text-sm text-tp-text-2">
            No market-data provider has confirmed this instrument yet.
          </p>
        ) : (
          <ul className="text-sm">
            {detail.providers.map((provider) => (
              <li key={`${provider.provider_id}-${provider.provider_symbol}`} className="py-0.5">
                <span className="font-semibold">{provider.provider_id}</span>{' '}
                <span className="tp-data">{provider.provider_symbol}</span>{' '}
                <span className="text-tp-muted">
                  {provider.data_available === false ? 'no data' : 'data available'}
                  {provider.tradable === true ? ' · tradable' : ''}
                  {provider.tradable === false ? ' · not tradable' : ''}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Where this came from">
        <dl>
          <Row
            label="Classified by"
            value={`${humanize(detail.provenance.classification_source)} (confidence ${detail.provenance.classification_confidence.toFixed(
              2,
            )}, a rule-strength label, not a probability)`}
          />
          <Row label="Sources" value={detail.provenance.sources.join(', ') || 'none recorded'} />
          {detail.provenance.first_seen_at && (
            <Row
              label="First seen"
              value={new Date(detail.provenance.first_seen_at).toLocaleDateString()}
            />
          )}
        </dl>
      </Section>
    </div>
  )
}
