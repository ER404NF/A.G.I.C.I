import { useEffect } from 'react'

// M2.19 / M2.102: the search shortcut is Ctrl+K (Windows/Linux) or Cmd+K
// (macOS). NOT a bare `/` — a global character shortcut would collide with
// typing. It never fires during IME composition, and never when another
// handler already claimed the event.
export function isSearchShortcut(event: KeyboardEvent): boolean {
  if (event.isComposing || event.defaultPrevented) return false
  if (event.key.toLowerCase() !== 'k') return false
  if (event.altKey || event.shiftKey) return false
  return event.ctrlKey || event.metaKey
}

export function useSearchShortcut(onTrigger: () => void): void {
  useEffect(() => {
    function handle(event: KeyboardEvent): void {
      if (!isSearchShortcut(event)) return
      event.preventDefault()
      onTrigger()
    }
    window.addEventListener('keydown', handle)
    return () => window.removeEventListener('keydown', handle)
  }, [onTrigger])
}
