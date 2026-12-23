import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import { queryKeys } from '../api/query-keys'
import type { components } from '../api/schema'

export type SetupItem = components['schemas']['SetupItemOut']
export type KeySet = components['schemas']['KeySetOut']
export type KeyField = components['schemas']['KeyFieldOut']

function unwrap<T>(result: { data?: T; error?: unknown }): T {
  if (!result.data) throw new ApiRequestError(normalizeApiError(result.error))
  return result.data
}

export function useSetupCheck() {
  return useQuery({
    queryKey: queryKeys.setupCheck,
    staleTime: 30_000,
    queryFn: async () => unwrap(await api.GET('/api/v1/setup')),
  })
}

// Which connections have a key form, and which fields are filled in. Never a value: the server has
// no way to give one back.
export function useSetupKeys() {
  return useQuery({
    queryKey: queryKeys.setupKeys,
    staleTime: 30_000,
    queryFn: async () => unwrap(await api.GET('/api/v1/setup/keys')),
  })
}

// Saved and removed keys take effect after a restart. This remembers that one is due, so the notice
// is still there after a visit to another page.
export function useRestartNeeded(): boolean {
  const { data } = useQuery<boolean>({
    queryKey: queryKeys.restartNeeded,
    queryFn: skipToken,
    gcTime: Infinity,
  })
  return data ?? false
}

function useKeysChanged() {
  const client = useQueryClient()
  return async () => {
    client.setQueryData(queryKeys.restartNeeded, true)
    await client.invalidateQueries({ queryKey: queryKeys.setupKeys })
    await client.invalidateQueries({ queryKey: queryKeys.setupCheck })
  }
}

export function useSaveKeys(keySetId: string) {
  const changed = useKeysChanged()
  return useMutation({
    // keys are not kept in the mutation cache after the form is done with them
    gcTime: 0,
    mutationFn: async (values: Record<string, string>) =>
      unwrap(
        await api.POST('/api/v1/setup/keys/{key_set_id}', {
          params: { path: { key_set_id: keySetId } },
          body: { values },
        }),
      ),
    onSuccess: changed,
  })
}

export function useRemoveKeys(keySetId: string) {
  const changed = useKeysChanged()
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST('/api/v1/setup/keys/{key_set_id}/remove', {
          params: { path: { key_set_id: keySetId } },
        }),
      ),
    onSuccess: changed,
  })
}

const RESTART_POLL_MS = 1000
// The old process may still answer for a moment, so an answer only counts after a gap or after this.
const RESTART_SETTLE_MS = 8000
const RESTART_TIMEOUT_MS = 90_000

export type RestartOutcome = 'back' | 'refused' | 'timeout'

async function isReady(): Promise<boolean> {
  try {
    const { data, response } = await api.GET('/health/ready')
    return response.ok && data?.status === 'ok'
  } catch {
    return false
  }
}

/** Asks the installed app to restart and waits until it answers again. */
export async function restartApp(): Promise<RestartOutcome> {
  try {
    const { response } = await api.POST('/api/v1/system/restart')
    if (!response.ok) return 'refused'
  } catch {
    return 'refused'
  }
  const started = Date.now()
  let wentAway = false
  while (Date.now() - started < RESTART_TIMEOUT_MS) {
    await new Promise((resolve) => setTimeout(resolve, RESTART_POLL_MS))
    const ready = await isReady()
    if (!ready) wentAway = true
    else if (wentAway || Date.now() - started >= RESTART_SETTLE_MS) return 'back'
  }
  return 'timeout'
}
