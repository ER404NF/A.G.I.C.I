import type { JSX } from 'react'
import { Link } from 'react-router'
import { PRODUCT_NAME } from '../../../lib/product'
import { ROUTES } from '../../../router/routes'

// M2.17: text plus a simple internal geometric mark — no remote assets or
// unlicensed fonts. The product name is configurable, not locked by the spec.
export function ProductMark(): JSX.Element {
  return (
    <Link
      to={ROUTES.app}
      aria-label={`${PRODUCT_NAME} home`}
      className="tp-target flex shrink-0 items-center justify-center gap-2 rounded-tp-md font-semibold text-tp-text sm:pr-2"
    >
      <span
        aria-hidden="true"
        className="inline-block h-4 w-4 rotate-45 rounded-[3px] bg-tp-accent"
      />
      {/* The visible name collapses below `sm`; the accessible name never does. */}
      <span aria-hidden="true" className="hidden sm:inline">
        {PRODUCT_NAME}
      </span>
    </Link>
  )
}
