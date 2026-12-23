import { api, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type FirstRun = components['schemas']['FirstRunOut']

// null = the check could not be made. That is not the same as "no owner needed".
export async function fetchFirstRun(): Promise<FirstRun | null> {
  try {
    const { data } = await api.GET('/api/v1/setup/first-run')
    return data ?? null
  } catch {
    return null
  }
}

export type CreateOwnerResult =
  | { kind: 'created' }
  | { kind: 'link_expired' }
  | { kind: 'exists' }
  | { kind: 'refused'; message: string }
  | { kind: 'unavailable' }

export async function createOwner(
  token: string,
  email: string,
  password: string,
): Promise<CreateOwnerResult> {
  try {
    const { response, error } = await api.POST('/api/v1/setup/owner', {
      body: { token, email, password },
    })
    if (response.status === 201) return { kind: 'created' }
    if (response.status === 403) return { kind: 'link_expired' }
    if (response.status === 409) return { kind: 'exists' }
    if (response.status === 422) {
      return { kind: 'refused', message: 'Check the email address and the password.' }
    }
    if (response.status === 429) {
      return { kind: 'refused', message: normalizeApiError(error).message }
    }
    return { kind: 'unavailable' }
  } catch {
    return { kind: 'unavailable' }
  }
}

export type ResetPasswordResult =
  { kind: 'done' } | { kind: 'link_expired' } | { kind: 'refused'; message: string }

/** Ends every session, also this browser's, and signs nobody in. */
export async function resetPassword(token: string, password: string): Promise<ResetPasswordResult> {
  const refused = (message: string) => ({ kind: 'refused', message }) as const
  try {
    const { response, error } = await api.POST('/api/v1/setup/reset-password', {
      body: { token, password },
    })
    if (response.ok) return { kind: 'done' }
    if (response.status === 403) return { kind: 'link_expired' }
    if (response.status === 409) {
      return refused('There is no sign-in on this computer yet. Close the app and open it again.')
    }
    if (response.status === 422) return refused('Choose a longer password.')
    if (response.status === 429) return refused(normalizeApiError(error).message)
  } catch {
    // the same answer as an unexpected status
  }
  return refused('The app did not answer. Wait a moment and try again.')
}
