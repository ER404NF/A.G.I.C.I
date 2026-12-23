import type { JSX } from 'react'
import { PRODUCT_NAME } from '../../lib/product'

// The product's name and mark above the pages outside the app shell (sign-in, first start).
export function ProductHeading(): JSX.Element {
  return (
    <h1 className="flex items-center gap-3 text-2xl font-semibold text-tp-text">
      <span
        aria-hidden="true"
        className="inline-block h-6 w-6 rotate-45 rounded-tp-sm bg-tp-accent"
      />
      {PRODUCT_NAME}
    </h1>
  )
}
