import { useEffect, useState } from 'react'

// Returns `value` after it has stopped changing for `delayMs`. The state is only
// set from the timer callback (never synchronously in the effect body).
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delayMs)
    return () => clearTimeout(timer)
  }, [value, delayMs])
  return debounced
}
