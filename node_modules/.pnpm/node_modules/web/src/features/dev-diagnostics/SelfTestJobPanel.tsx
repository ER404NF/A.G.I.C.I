import { useState, type JSX } from 'react'
import { ApiRequestError } from '../../api/client'
import { useJob, useSubmitSelfTest } from '../../jobs/queries'

// Development-only proof that API -> queue -> worker -> result works end
// to end (M1.15.4 / M1.26.1 E2E scenarios 6-7): submits a
// `system.self_test` job and polls it until it finishes.
export function SelfTestJobPanel(): JSX.Element {
  const submit = useSubmitSelfTest()
  const [jobId, setJobId] = useState<string | null>(null)
  const job = useJob(jobId)

  const submitError =
    submit.error instanceof ApiRequestError
      ? submit.error.shape.message
      : submit.error
        ? 'Could not submit the job.'
        : null

  return (
    <section aria-labelledby="self-test-heading">
      <h2 id="self-test-heading">Background job self-test</h2>
      <button
        type="button"
        disabled={submit.isPending}
        onClick={() =>
          submit.mutate('hello-worker', {
            onSuccess: (created) => setJobId(created.id),
          })
        }
      >
        Run self-test job
      </button>
      {submitError && <p role="alert">{submitError}</p>}
      {job.data && <p data-testid="job-status">Job status: {job.data.status}</p>}
      {job.data?.status === 'succeeded' && job.data.result && (
        <pre data-testid="job-result">{JSON.stringify(job.data.result, null, 2)}</pre>
      )}
      {job.data?.status === 'failed' && <p role="alert">Job failed: {job.data.error_code}</p>}
    </section>
  )
}
