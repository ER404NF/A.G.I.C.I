import { useSyncExternalStore } from 'react'

// M2.49: subscribe to `matchMedia` rather than reading `window.innerWidth` on
// every render. `useSyncExternalStore` keeps it tear-free.
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (notify) => {
      const list = safeMatchMedia(query)
      list?.addEventListener('change', notify)
      return () => list?.removeEventListener('change', notify)
    },
    () => safeMatchMedia(query)?.matches ?? false,
    () => false,
  )
}

function safeMatchMedia(query: string): MediaQueryList | null {
  try {
    return typeof window.matchMedia === 'function' ? window.matchMedia(query) : null
  } catch {
    return null
  }
}
