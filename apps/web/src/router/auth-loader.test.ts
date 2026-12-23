import { QueryClient } from '@tanstack/react-query'
import { afterEach, describe, expect, it } from 'vitest'
import { PRIVATE_QUERY_ROOTS, queryKeys } from '../api/query-keys'
import {
  getActiveAiConversation,
  setActiveAiConversation,
} from '../features/ai/active-conversation'
import { getActiveRun, setActiveRun } from '../features/ai/active-run'
import { clearPrivateData } from './auth-loader'

afterEach(() => {
  setActiveAiConversation(null)
  setActiveRun(null)
})

// every query key a service writes by hand, read from the source (Vite's raw glob, no node:fs)
const services = import.meta.glob('../services/*.ts', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

describe('clearPrivateData', () => {
  it('covers the data of every service that writes its own query key', () => {
    const roots = Object.entries(services)
      .filter(([path]) => !path.includes('.test.'))
      .flatMap(([, text]) => [...text.matchAll(/(?:queryKey: |KEY = )\['([a-z-]+)'/g)])
      .map((match) => match[1])
    expect(roots).toContain('traders')
    expect(
      roots.filter((root) => !(PRIVATE_QUERY_ROOTS as readonly string[]).includes(root!)),
    ).toEqual([])
  })

  it('drops the stored conversations the assistant panel had loaded (M10.125)', () => {
    const client = new QueryClient()
    client.setQueryData(queryKeys.aiConversations, [{ conversation_id: 'c1', title: 'Private' }])
    clearPrivateData(client)
    expect(client.getQueryData(queryKeys.aiConversations)).toBeUndefined()
  })

  it('forgets which conversation the panel was showing', () => {
    setActiveAiConversation('c1')
    clearPrivateData(new QueryClient())
    expect(getActiveAiConversation()).toBeNull()
  })

  it('forgets the run the panel was waiting for', () => {
    setActiveRun({ runId: 'r1', question: 'Private question', conversationId: 'c1' })
    clearPrivateData(new QueryClient())
    expect(getActiveRun()).toBeNull()
  })

  it('treats the assistant as private data', () => {
    expect(PRIVATE_QUERY_ROOTS).toContain('ai')
  })

  it('leaves nothing under any private root', () => {
    const client = new QueryClient()
    for (const root of PRIVATE_QUERY_ROOTS) client.setQueryData([root, 'x'], 'secret')
    clearPrivateData(client)
    for (const root of PRIVATE_QUERY_ROOTS) expect(client.getQueryData([root, 'x'])).toBeUndefined()
  })
})
