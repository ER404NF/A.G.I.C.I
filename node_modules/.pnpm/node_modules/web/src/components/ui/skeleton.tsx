import type { JSX } from 'react'

// M2.56 / M2.89: fixed-size placeholder so loading never shifts the layout.
// Purely visual: the loading region itself announces status (`aria-busy`).
export function Skeleton({ className = '' }: { className?: string }): JSX.Element {
  return (
    <div aria-hidden="true" className={`animate-pulse rounded-tp-sm bg-tp-surface ${className}`} />
  )
}
