import { useId, useState, type JSX } from 'react'
import {
  useIssuerFilings,
  type AmendmentFilter,
  type FilingSummary,
} from '../../../services/fundamentals.service'
import { ErrorState } from '../../../components/ui/error-state'
import { Skeleton } from '../../../components/ui/skeleton'
import { formatInstant } from '../format'
import { safeExternalUrl } from '../safe-url'

const FORMS = ['10-K', '10-Q', '8-K', '20-F', '6-K', '40-F'] as const
const PAGE = 25

function FilingRow({ filing }: { filing: FilingSummary }): JSX.Element {
  const href = safeExternalUrl(filing.primary_document_url)
  return (
    <tr className="border-t border-tp-line align-top">
      <th scope="row" className="py-1 pr-3 text-left font-semibold text-tp-text">
        {filing.form_type}
        {filing.is_amendment && <span className="ml-1 text-xs text-tp-muted">amendment</span>}
        {!filing.in_v1_scope && <span className="ml-1 text-xs text-tp-muted">out of scope</span>}
        {/* M8.47: never let a consolidated and an unconsolidated report look alike */}
        {filing.consolidation_scope && filing.consolidation_scope !== 'UNKNOWN' && (
          <span className="ml-1 text-xs text-tp-muted">
            {filing.consolidation_scope.toLowerCase()}
          </span>
        )}
        {filing.languages.length > 0 && (
          <span className="ml-1 text-xs uppercase text-tp-muted">
            <span className="sr-only">languages: </span>
            {filing.languages.join(' / ')}
          </span>
        )}
      </th>
      <td className="tp-data px-2 py-1">{filing.filed_date}</td>
      <td className="tp-data px-2 py-1">{formatInstant(filing.accepted_at)}</td>
      <td className="tp-data px-2 py-1">{filing.report_period_end ?? '—'}</td>
      <td className="px-2 py-1">
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-tp-accent underline"
          >
            Open
            <span className="sr-only">
              {' '}
              {filing.form_type} filed {filing.filed_date}
            </span>
          </a>
        ) : (
          <span className="text-tp-muted">—</span>
        )}
      </td>
    </tr>
  )
}

// M8.65: the filing history. Filed date, acceptance time and report period are three columns
// because they are three different things (M8.7).
export function FilingsList({ issuerId }: { issuerId: string }): JSX.Element {
  const formId = useId()
  const amendId = useId()
  const [form, setForm] = useState<string | null>(null)
  const [amendments, setAmendments] = useState<AmendmentFilter>('include')
  const [limit, setLimit] = useState(PAGE)
  const query = useIssuerFilings(issuerId, { form, amendments, limit })

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3 text-sm">
        <div className="flex flex-col gap-1">
          <label htmlFor={formId} className="text-tp-muted">
            Form
          </label>
          <select
            id={formId}
            value={form ?? ''}
            onChange={(event) => {
              setForm(event.target.value || null)
              setLimit(PAGE)
            }}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            <option value="">All forms</option>
            {FORMS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={amendId} className="text-tp-muted">
            Amendments
          </label>
          <select
            id={amendId}
            value={amendments}
            onChange={(event) => {
              setAmendments(event.target.value as AmendmentFilter)
              setLimit(PAGE)
            }}
            className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 text-tp-text"
          >
            <option value="include">Included</option>
            <option value="exclude">Hidden</option>
            <option value="only">Only amendments</option>
          </select>
        </div>
      </div>

      {query.isPending && <Skeleton className="h-24 w-full" />}
      {query.isError && (
        <ErrorState
          title="Filings are unavailable"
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
      {query.data &&
        (query.data.filings.length === 0 ? (
          <p className="text-sm text-tp-text-2">
            No filings match. Company filings are not collected in this version, so the list stays
            empty for most companies.
          </p>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[34rem] border-collapse text-sm">
                <caption className="sr-only">Filings, newest first</caption>
                <thead>
                  <tr className="text-left text-tp-muted">
                    <th scope="col" className="py-1 pr-3 font-semibold">
                      Form
                    </th>
                    <th scope="col" className="px-2 py-1 font-semibold">
                      Filed
                    </th>
                    <th scope="col" className="px-2 py-1 font-semibold">
                      Accepted
                    </th>
                    <th scope="col" className="px-2 py-1 font-semibold">
                      Period end
                    </th>
                    <th scope="col" className="px-2 py-1 font-semibold">
                      Document
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {query.data.filings.map((filing) => (
                    <FilingRow key={filing.filing_id} filing={filing} />
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-tp-muted">
              Showing {query.data.filings.length} of {query.data.total}.
            </p>
            {query.data.total > query.data.filings.length && (
              <button
                type="button"
                onClick={() => setLimit((current) => current + PAGE)}
                className="tp-target self-start rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text"
              >
                Show more
              </button>
            )}
          </>
        ))}
    </div>
  )
}
