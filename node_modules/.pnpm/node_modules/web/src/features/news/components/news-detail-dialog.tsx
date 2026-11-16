import { useState, type JSX } from 'react'
import { Dialog } from 'radix-ui'
import { formatInstant } from '../../../lib/format-time'
import { Z } from '../../../lib/z-index'
import { useNewsDetail } from '../../../services/news.service'
import { BASIS_LABEL, STATUS_LABEL } from '../status-labels'

const CONFIDENCE: Record<string, string> = {
  EXPLICIT_OFFSET: 'the publisher gave an exact time',
  DECLARED_ZONE: "converted using the source's documented time zone",
  UNKNOWN_ZONE: 'the publisher gave no time zone, so no exact time is claimed',
  UNPARSEABLE: 'the publisher’s time could not be read',
}

const POLICY: Record<string, string> = {
  METADATA_ONLY:
    'This app keeps only the headline, snippet, link and a fingerprint of this source.',
  STORE_PAYLOAD: 'This app also keeps the fetched feed for this source.',
}

function Row({ label, children }: { label: string; children: React.ReactNode }): JSX.Element {
  return (
    <div className="flex flex-wrap gap-x-3 py-1 text-sm">
      <dt className="w-40 shrink-0 text-tp-muted">{label}</dt>
      <dd className="tp-wrap min-w-0 flex-1 text-tp-text">{children}</dd>
    </div>
  )
}

function Body({ newsId }: { newsId: string }): JSX.Element {
  const query = useNewsDetail(newsId)
  if (query.isPending) return <p className="text-sm text-tp-text-2">Loading…</p>
  if (query.isError) {
    return <p className="text-sm text-tp-text">The details could not be loaded. Try again later.</p>
  }
  const { item, revisions, copyright_policy: policy } = query.data
  return (
    <div className="flex flex-col gap-3">
      <dl>
        <Row label="Source">
          {item.source_name}
          {item.is_official ? ' (official source)' : ''}
        </Row>
        <Row label="Published">
          {item.published_at ? formatInstant(item.published_at) : 'no exact time claimed'}
          {item.published_at_original && (
            <span className="block text-xs text-tp-muted">
              The publisher wrote <span className="tp-data">{item.published_at_original}</span>
              {item.published_at_confidence &&
                `: ${CONFIDENCE[item.published_at_confidence] ?? item.published_at_confidence}`}
            </span>
          )}
        </Row>
        <Row label="First seen here">
          {formatInstant(item.first_observed_at)}
          <span className="block text-xs text-tp-muted">
            This is the time research uses: nothing here was known before it.
          </span>
        </Row>
        <Row label="Last seen">{formatInstant(item.last_observed_at)}</Row>
        <Row label="Status">{STATUS_LABEL[item.status] ?? 'As published'}</Row>
        {item.flags.length > 0 && <Row label="Notes">{item.flags.join(', ')}</Row>}
        <Row label="What is kept">{POLICY[policy] ?? policy}</Row>
      </dl>
      <section aria-labelledby={`rev-${newsId}`}>
        <h3 id={`rev-${newsId}`} className="mb-1 text-sm font-semibold text-tp-text">
          Versions ({revisions.length})
        </h3>
        <ol className="flex flex-col gap-2">
          {revisions.map((revision) => (
            <li
              key={revision.revision_number}
              className="rounded-tp-md border border-tp-line p-2 text-sm"
            >
              <p className="text-xs text-tp-muted">
                Version {revision.revision_number}, seen {formatInstant(revision.observed_at)},{' '}
                {BASIS_LABEL[revision.basis] ?? revision.basis}
              </p>
              {STATUS_LABEL[revision.status] && (
                <p className="text-xs font-semibold text-tp-text">
                  {STATUS_LABEL[revision.status]}
                </p>
              )}
              <p className="tp-wrap font-semibold text-tp-text">{revision.title}</p>
              {revision.summary && <p className="tp-wrap text-tp-text-2">{revision.summary}</p>}
              {revision.note && (
                <p className="tp-wrap mt-1 text-xs text-tp-text-2">Note: {revision.note}</p>
              )}
            </li>
          ))}
        </ol>
        <p className="mt-1 text-xs text-tp-muted">{query.data.note}</p>
      </section>
    </div>
  )
}

// The details of one item: how far its time can be trusted, when we first saw it, and every version
// that was published, so a correction never hides what was first claimed.
export function NewsDetailDialog({
  newsId,
  title,
}: {
  newsId: string
  title: string
}): JSX.Element {
  const [open, setOpen] = useState(false)
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger className="tp-target inline-flex items-center rounded-tp-md px-2 text-xs text-tp-accent underline">
        Details and versions
        <span className="sr-only"> of {title}</span>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
        <Dialog.Content
          style={{ zIndex: Z.modal }}
          aria-describedby={undefined}
          className="fixed left-1/2 top-1/2 flex max-h-[90vh] w-[min(36rem,calc(100%-2rem))] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-y-auto rounded-tp-md border border-tp-line-strong bg-tp-panel p-4 shadow-2xl"
        >
          <Dialog.Title className="tp-wrap text-base font-semibold text-tp-text">
            {title}
          </Dialog.Title>
          {open && <Body newsId={newsId} />}
          <Dialog.Close className="tp-target self-end rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 font-semibold text-tp-text">
            Close
          </Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
