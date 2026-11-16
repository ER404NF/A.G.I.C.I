import type { JSX } from 'react'
import { Link } from 'react-router'
import { ROUTES } from '../../router/routes'
import { pickStripBadges, useCapabilities } from '../../services/capabilities.service'
import { Skeleton } from '../ui/skeleton'
import { CapabilityBadge } from './capability-badge'

// M2.24 / M2.54 / M2.95: "Data & model sources" — read from the internal
// capabilities contract, never hard-coded. Loading shows fixed-size skeletons;
// failure shows a short text and never blocks Home or search. Long licensing
// detail belongs on the Data Sources page, not here.
export function CapabilityStrip(): JSX.Element {
  const { data, isPending, isError } = useCapabilities()

  return (
    <section aria-labelledby="capability-strip-heading" className="w-full max-w-2xl">
      <h2
        id="capability-strip-heading"
        className="mb-3 text-center text-sm font-semibold text-tp-text-2"
      >
        Data &amp; model sources
      </h2>

      {isPending && (
        <div aria-busy="true" className="flex flex-wrap justify-center gap-2">
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="h-9 w-32" />
          ))}
        </div>
      )}

      {isError && (
        <p role="status" className="text-center text-sm text-tp-text-2">
          Data-source status unavailable
        </p>
      )}

      {data && (
        <>
          <ul className="flex flex-wrap justify-center gap-2">
            {pickStripBadges(data).map((capability) => (
              <CapabilityBadge key={capability.id} capability={capability} />
            ))}
          </ul>
          <p className="mt-3 text-center text-sm">
            <Link to={ROUTES.settingsDataSources} className="text-tp-accent underline">
              View all data sources
            </Link>
          </p>
        </>
      )}
    </section>
  )
}
