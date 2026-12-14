import type { JSX, ReactNode } from 'react'
import { Dialog } from 'radix-ui'
import { useFilingDetail } from '../../../services/fundamentals.service'
import { Z } from '../../../lib/z-index'
import { explainReason, formatDate, formatInstant, formatValue } from '../format'
import { metricInfo } from '../metric-info'
import { safeExternalUrl } from '../safe-url'
import type { Cell } from '../overview-model'

// M8.39 / M8.68: any value can open where it came from. The dialog shows the exact stored value,
// the canonical metric and source tag, the period, when it was filed/accepted and when it became
// knowable, the form and accession, the link, and the normalization status. A derived value says it
// is derived, by what formula, from how many inputs; it is never presented as "reported".

function Row({ label, children }: { label: string; children: ReactNode }): JSX.Element {
  return (
    <div className="flex flex-wrap gap-x-3 py-1 text-sm">
      <dt className="w-40 shrink-0 text-tp-muted">{label}</dt>
      <dd className="tp-wrap min-w-0 flex-1 text-tp-text">{children}</dd>
    </div>
  )
}

function SafeLink({ href, children }: { href: string | null; children: ReactNode }): JSX.Element {
  const link = safeExternalUrl(href)
  if (!link) return <span className="text-tp-muted">no link available</span>
  return (
    <a
      href={link}
      target="_blank"
      rel="noopener noreferrer"
      className="tp-wrap text-tp-accent underline"
    >
      {children}
    </a>
  )
}

function period(cell: Extract<Cell, { mode: 'value' }>): string {
  const p = cell.point
  if (p.instant_date) return `as of ${formatDate(p.instant_date)}`
  return `${formatDate(p.period_start)} to ${formatDate(p.period_end)}`
}

function ValueBody({
  cell,
  historical,
}: {
  cell: Extract<Cell, { mode: 'value' }>
  historical: boolean
}): JSX.Element {
  const p = cell.point
  const filing = useFilingDetail(p.source.filing_id)
  const derived = p.origin === 'DERIVED'
  return (
    <dl>
      <Row label="Value">
        <span className="tp-data">{p.value}</span> <span className="text-tp-muted">{p.unit}</span>
      </Row>
      <Row label="Origin">
        {derived
          ? `Derived here, not reported by the company${p.formula ? ` (${p.formula})` : ''}`
          : 'Reported by the company'}
      </Row>
      <Row label="Canonical metric">
        {metricInfo(p.metric).label} <span className="tp-data text-tp-muted">{p.metric}</span>
      </Row>
      <Row label="Source tag">
        {p.source.concept ? (
          <span className="tp-data">{p.source.concept}</span>
        ) : (
          <span className="text-tp-muted">none: built from {p.source_fact_ids.length} inputs</span>
        )}
      </Row>
      <Row label="Period">
        {period(cell)} <span className="text-tp-muted">{p.period_semantics}</span>
      </Row>
      <Row label="Filed">
        {filing.data ? formatDate(filing.data.filed_date) : filing.isError ? 'unavailable' : '…'}
      </Row>
      <Row label="Accepted">
        {filing.data
          ? formatInstant(filing.data.accepted_at)
          : filing.isError
            ? 'unavailable'
            : '…'}
      </Row>
      <Row label="Knowable from">{formatInstant(p.knowledge_start)}</Row>
      <Row label="Form">{p.source.form}</Row>
      <Row label="Accession">
        <span className="tp-data">{p.source.accession}</span>
      </Row>
      <Row label="Source">
        <SafeLink href={p.source.url}>Open the filing</SafeLink>
      </Row>
      <Row label="Normalization">
        {p.status.toLowerCase()}
        {p.flags.length > 0 ? ` · ${p.flags.join(', ')}` : ''}
        {!historical && p.confirmed_by.length > 0
          ? ` · repeated unchanged in ${p.confirmed_by.length} later filing${
              p.confirmed_by.length === 1 ? '' : 's'
            }`
          : ''}
      </Row>
    </dl>
  )
}

function TtmBody({ cell }: { cell: Extract<Cell, { mode: 'ttm' }> }): JSX.Element {
  const p = cell.point
  return (
    <dl>
      <Row label="Value">
        {p.value === null ? (
          <span>Unavailable: {explainReason(p.reason)}</span>
        ) : (
          <>
            <span className="tp-data">{p.value}</span>{' '}
            <span className="text-tp-muted">{p.unit}</span>
          </>
        )}
      </Row>
      <Row label="Origin">Derived here, not reported by the company</Row>
      <Row label="Formula">
        <span className="tp-data">{p.formula}</span>{' '}
        <span className="text-tp-muted">{p.formula_version}</span>
      </Row>
      <Row label="Trailing window">
        {p.period_start && p.period_end
          ? `${formatDate(p.period_start)} to ${formatDate(p.period_end)}`
          : `ending ${formatDate(p.quarter_end)}`}
      </Row>
      <Row label="Inputs">{p.input_fact_ids.length} normalized quarterly facts</Row>
      <Row label="Knowable from">{formatInstant(p.knowledge_start)}</Row>
      <Row label="Calculated">{formatInstant(p.calculated_at)}</Row>
      {p.flags.length > 0 && <Row label="Flags">{p.flags.join(', ')}</Row>}
    </dl>
  )
}

export function ProvenanceCell({
  cell,
  label,
  historical = false,
}: {
  cell: Cell
  label: string
  historical?: boolean
}): JSX.Element {
  const text =
    cell.mode === 'value'
      ? formatValue(cell.point.value, cell.point.unit)
      : cell.point.value === null
        ? 'n/a'
        : formatValue(cell.point.value, cell.point.unit ?? '')
  const derived = cell.mode === 'ttm' || cell.point.origin === 'DERIVED'
  return (
    <Dialog.Root>
      <Dialog.Trigger
        aria-label={`${label}: ${text}${derived ? ', derived' : ''}. Show where this came from`}
        className="tp-target tp-data inline-flex items-center justify-end gap-1 rounded-tp-md px-2 text-right hover:bg-tp-elevated"
      >
        {text}
        {derived && (
          <span aria-hidden="true" className="text-xs text-tp-muted">
            d
          </span>
        )}
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 flex max-h-[90vh] w-[min(34rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-2 overflow-y-auto rounded-tp-md border border-tp-line-strong bg-tp-panel p-4 shadow-2xl"
        >
          <Dialog.Title className="text-base font-semibold text-tp-text">
            {label} — where this came from
          </Dialog.Title>
          {cell.mode === 'value' ? (
            <ValueBody cell={cell} historical={historical} />
          ) : (
            <TtmBody cell={cell} />
          )}
          <Dialog.Close className="tp-target self-end rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text">
            Close
          </Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
