import { useSyncExternalStore } from 'react'

// The assistant run that is still going while the panel is closed (M10.101). A run belongs to the
// server and carries on if the panel is closed or the page navigates; this remembers which one, so
// that reopening the panel can pick it up again instead of showing nothing until it has finished.
// Memory only, private data: signing out clears it, and a reload forgets it (the answer is in the
// stored conversation by then).

export interface ActiveRun {
  runId: string
  question: string
  conversationId: string | null
}

let current: ActiveRun | null = null
const listeners = new Set<() => void>()

export function setActiveRun(run: ActiveRun | null): void {
  if (current === run) return
  current = run
  for (const listener of listeners) listener()
}

export function getActiveRun(): ActiveRun | null {
  return current
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useActiveRun(): ActiveRun | null {
  return useSyncExternalStore(subscribe, getActiveRun, getActiveRun)
}
