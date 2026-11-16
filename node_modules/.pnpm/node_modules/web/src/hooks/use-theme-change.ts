import { useEffect, useRef } from 'react'

// Calls `onChange` whenever the app's theme changes (the `data-theme` attribute on <html>, set by
// `applyTheme`), whoever changed it: the settings page, or the system theme followed live. A canvas
// cannot read CSS variables by itself, so a chart uses this to resolve its colours again.
export function useOnThemeChange(onChange: () => void): void {
  const latest = useRef(onChange)
  useEffect(() => {
    latest.current = onChange
  })
  useEffect(() => {
    if (typeof MutationObserver === 'undefined') return undefined
    const observer = new MutationObserver(() => latest.current())
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme'],
    })
    return () => observer.disconnect()
  }, [])
}
