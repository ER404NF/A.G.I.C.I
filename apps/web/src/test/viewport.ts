import { vi } from 'vitest'

// jsdom has no layout, so `matchMedia` is simulated from a chosen viewport
// width. Supports the `(min-width: Npx)` / `(max-width: Npx)` queries the app
// uses; anything else reports no match.
export function setViewport(width: number): void {
  const matches = (query: string): boolean => {
    const min = /\(min-width:\s*(\d+)px\)/.exec(query)
    const max = /\(max-width:\s*(\d+)px\)/.exec(query)
    if (min) return width >= Number(min[1])
    if (max) return width <= Number(max[1])
    return false
  }
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matches(query),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
    onchange: null,
  }))
  Object.defineProperty(window, 'innerWidth', {
    configurable: true,
    value: width,
  })
}

export const DESKTOP = 1440
export const TABLET = 1024
export const MOBILE = 390
