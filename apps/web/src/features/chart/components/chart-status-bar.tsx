// M5.52-M5.54, M5.109-M5.115 (05-B5): the source, its freshness and the instrument's lifecycle as
// words in badges (never a colour alone), and one banner for what needs saying about the data:
// no source, a source that does not answer, older history loading, a real gap, an inactive
// instrument. A banner sits beside a usable chart; it never covers it.
import { Link, useInRouterContext } from 'react-router'
import type { JSX } from 'react'
import { ROUTES } from '../../../router/routes'
import type { ChartDataStatus } from '../chart-engine/chart-status'
import type { FreshnessChip, LifecycleBadge, SourceBadge } from '../chart-engine/chart-badges'
import type { LiveNotice } from '../chart-engine/chart-live'

export interface ChartStatusBarProps {
  source: SourceBadge | null
  freshness: FreshnessChip | null
  lifecycle: LifecycleBadge | null
  banner: ChartDataStatus | null
  // what is true of the live feed when it is not simply working (05-B7)
  liveNotice?: LiveNotice | null
  onRetry: () => void
}

const BADGE =
  'inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-2 py-0.5 text-xs font-semibold text-tp-text'

const LINK =
  'tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong px-3 text-sm font-semibold text-tp-text'

export function ChartStatusBar({
  source,
  freshness,
  lifecycle,
  banner,
  liveNotice = null,
  onRetry,
}: ChartStatusBarProps): JSX.Element | null {
  // the chart also renders on its own (tests, embeds) where there is no router to navigate with
  const inRouter = useInRouterContext()
  const badgeNotice = liveNotice?.badge === undefined ? null : liveNotice
  const paragraphNotice = liveNotice?.badge === undefined ? liveNotice : null
  if (
    source === null &&
    freshness === null &&
    lifecycle === null &&
    banner === null &&
    liveNotice === null
  ) {
    // the badges arrive after the chart does; their row is held open so the chart does not jump down
    return <div aria-hidden="true" className="min-h-6" />
  }
  return (
    <div className="flex flex-col gap-1">
      {(source !== null || freshness !== null || lifecycle !== null || badgeNotice !== null) && (
        <ul aria-label="Data source" className="flex min-h-6 flex-wrap items-center gap-1">
          {source !== null && (
            <li className={BADGE} title={source.details}>
              {source.headline}
            </li>
          )}
          {freshness !== null && (
            <li className={BADGE} title={freshness.reason}>
              {freshness.text}
            </li>
          )}
          {lifecycle !== null && <li className={BADGE}>{lifecycle.text}</li>}
          {badgeNotice !== null && (
            <li className={BADGE} title={badgeNotice.text}>
              {badgeNotice.badge}
            </li>
          )}
        </ul>
      )}
      {paragraphNotice !== null && (
        <p role="status" className="text-sm text-tp-text-2">
          {paragraphNotice.text}
        </p>
      )}
      {banner !== null && (
        <div
          role="status"
          className="flex flex-wrap items-center gap-2 rounded-tp-md border border-tp-line bg-tp-surface px-3 py-1 text-sm text-tp-text-2"
        >
          <span>{banner.message}</span>
          {banner.action === 'RETRY' && (
            <button
              type="button"
              onClick={onRetry}
              className="tp-target rounded-tp-md border border-tp-line-strong px-3 text-sm font-semibold text-tp-text"
            >
              Retry
            </button>
          )}
          {banner.action === 'OPEN_SETUP' &&
            (inRouter ? (
              <Link to={ROUTES.settingsSetup} className={LINK}>
                Open the setup page
              </Link>
            ) : (
              <a href={ROUTES.settingsSetup} className={LINK}>
                Open the setup page
              </a>
            ))}
          {banner.action === 'VIEW_DATA_SOURCES' &&
            (inRouter ? (
              <Link to={ROUTES.settingsDataSources} className={LINK}>
                View data sources
              </Link>
            ) : (
              <a href={ROUTES.settingsDataSources} className={LINK}>
                View data sources
              </a>
            ))}
        </div>
      )}
    </div>
  )
}
