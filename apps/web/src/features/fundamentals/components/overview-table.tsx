import type { JSX } from 'react'
import { buildOverview, isEmpty } from '../overview-model'
import type { FundamentalsView } from '../../../services/fundamentals.service'
import { ProvenanceCell } from './provenance-dialog'

// Rows are metrics, columns are period ends (newest first). Every number is a button that opens
// where it came from. A blank cell is a value the server does not have for that period: it is
// shown as "—", never as zero.
export function OverviewTable({
  view,
  periodLabel,
  asOfDate,
}: {
  view: FundamentalsView
  asOfDate?: string
  periodLabel: string
}): JSX.Element {
  const model = buildOverview(view)
  if (isEmpty(model)) {
    return (
      <p className="text-sm text-tp-text-2">
        {asOfDate ? (
          `No fundamentals in this dataset are available for this view by the end of ${asOfDate} UTC.`
        ) : (
          <>
            Nothing is available for this view. Filed numbers appear here once this company&apos;s
            SEC filings have been loaded and normalized.
          </>
        )}
      </p>
    )
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[32rem] border-collapse text-sm">
        <caption className="sr-only">
          {periodLabel} fundamentals by period end. Each value opens its source.
        </caption>
        <thead>
          <tr>
            <th scope="col" className="py-1 pr-3 text-left font-semibold text-tp-muted">
              Metric
            </th>
            {model.columns.map((date) => (
              <th
                key={date}
                scope="col"
                className="tp-data px-2 py-1 text-right font-semibold text-tp-muted"
              >
                {date}
              </th>
            ))}
          </tr>
        </thead>
        {model.groups.map((group) => (
          <tbody key={group.title}>
            <tr>
              <th
                scope="colgroup"
                colSpan={model.columns.length + 1}
                className="border-t border-tp-line pt-3 pb-1 text-left text-xs font-semibold uppercase tracking-wide text-tp-muted"
              >
                {group.title}
              </th>
            </tr>
            {group.rows.map((row) => (
              <tr key={row.metric} className="border-t border-tp-line">
                <th scope="row" className="py-0.5 pr-3 text-left font-normal text-tp-text">
                  {row.label}
                </th>
                {row.cells.map((cell, index) => (
                  <td key={model.columns[index]} className="px-0 py-0.5 text-right">
                    {cell ? (
                      <ProvenanceCell
                        cell={cell}
                        historical={Boolean(asOfDate)}
                        label={`${row.label}, ${model.columns[index] ?? ''}`}
                      />
                    ) : (
                      <span aria-label="no value" className="px-2 text-tp-muted">
                        —
                      </span>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
      <p className="mt-2 text-xs text-tp-muted">
        <span className="tp-data">d</span> marks a value computed here from filed numbers; the rest
        are as filed. Balance-sheet values are as-of dates.
      </p>
    </div>
  )
}
