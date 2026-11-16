import { useSyncExternalStore } from 'react'

// Which stored conversation the assistant panel is showing (M10.43), kept in memory only so that
// closing and reopening the panel returns to it. It is private data: signing out clears it, and a
// page reload starts a new conversation.

let current: string | null = null
const listeners = new Set<() => void>()

export function setActiveAiConversation(id: string | null): void {
  if (current === id) return
  current = id
  for (const listener of listeners) listener()
}

export function getActiveAiConversation(): string | null {
  return current
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function useActiveAiConversation(): string | null {
  return useSyncExternalStore(subscribe, getActiveAiConversation, getActiveAiConversation)
}
