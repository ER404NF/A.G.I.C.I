import { Loader2 } from 'lucide-react'
import type { JSX } from 'react'

// A loading spinner (allowed motion, M2.44); reduced motion removes the spin
// via accessibility.css. Decorative — the surrounding text carries meaning.
export function Spinner({ className = '' }: { className?: string }): JSX.Element {
  return <Loader2 aria-hidden="true" className={`h-4 w-4 animate-spin ${className}`} />
}
