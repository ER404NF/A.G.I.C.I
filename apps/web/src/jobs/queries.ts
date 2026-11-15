import { useMutation, useQuery } from '@tanstack/react-query'
import { api, ApiRequestError, normalizeApiError } from '../api/client'
import type { components } from '../api/schema'

export type Job = components['schemas']['JobOut']

const TERMINAL_STATUSES = new Set<Job['status']>(['succeeded', 'failed', 'cancelled'])

export function isTerminal(status: Job['status']): boolean {
  return TERMINAL_STATUSES.has(status)
}

export const JOB_POLL_INTERVAL_MS = 500

// `POST /api/v1/jobs/self-test` (M1.15.4). `client.ts`'s middleware adds
// the `X-CSRF-Token` header for this state-changing call (M1.8.7).
export function useSubmitSelfTest() {
  return useMutation({
    mutationFn: async (message: string): Promise<Job> => {
      const { data, error } = await api.POST('/api/v1/jobs/self-test', {
        body: { message },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
  })
}

// `GET /api/v1/jobs/{job_id}`, polled until the job reaches a terminal
// status (M1.26.1 E2E scenario 7: "UI polls/shows job succeeded").
export function useJob(jobId: string | null) {
  return useQuery({
    queryKey: ['job', jobId],
    enabled: jobId !== null,
    queryFn: async (): Promise<Job> => {
      const { data, error } = await api.GET('/api/v1/jobs/{job_id}', {
        params: { path: { job_id: jobId as string } },
      })
      if (!data) throw new ApiRequestError(normalizeApiError(error))
      return data
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status !== undefined && isTerminal(status) ? false : JOB_POLL_INTERVAL_MS
    },
    retry: false,
  })
}
