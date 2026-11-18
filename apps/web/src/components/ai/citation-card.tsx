import type { JSX } from 'react'
import type { AiCitation } from '../../api/ai-events'
import { formatInstant } from '../../lib/format-time'
import { citationAnchor, sourceTypeLabel } from '../../features/ai/citation-labels'
import { safeExternalUrl } from '../../lib/safe-url'

// M10.36: a citation as the user sees it. Every field was set by the server from the data a tool
// returned; the page adds nothing and invents no link. Only an https address is ever a link.

export function CitationCard({
  citation,
  number,
  turnId,
}: {
  citation: AiCitation
  number: number
  turnId: string
}): JSX.Element {
  const link = safeExternalUrl(citation.source_url)
  const label = sourceTypeLabel(citation.source_type)
  return (
    <li
      id={citationAnchor(turnId, number)}
      className="flex gap-2 rounded-tp-md border border-tp-line bg-tp-panel p-2 text-sm"
    >
      <span aria-hidden="true" className="tp-data shrink-0 text-tp-muted">
        [{number}]
      </span>
      <div className="min-w-0 flex-1">
        <p className="tp-wrap font-semibold text-tp-text">
          <span className="sr-only">Source {number}: </span>
          {citation.title ?? label}
        </p>
        <p className="tp-wrap text-tp-text-2">
          {label}
          {citation.publisher ? ` · ${citation.publisher}` : ''}
          {citation.locator ? ` · ${citation.locator}` : ''}
        </p>
        {citation.published_at && (
          <p className="text-tp-muted">Published {formatInstant(citation.published_at)}</p>
        )}
        {citation.first_observed_at && (
          <p className="text-tp-muted">First seen {formatInstant(citation.first_observed_at)}</p>
        )}
        {link && (
          <a
            href={link}
            target="_blank"
            rel="noopener noreferrer"
            className="tp-wrap text-tp-accent underline"
          >
            Open the source<span className="sr-only"> (opens in a new tab)</span>
          </a>
        )}
      </div>
    </li>
  )
}
