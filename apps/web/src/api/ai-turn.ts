import { type AiEvent, parseFrames } from './ai-events'
import { ApiRequestError, api, normalizeApiError } from './client'
import type { components } from './schema'

// M10.51, M10.100-M10.101: one assistant run as a stream of events. The requests go through the one
// configured API client (so the session cookie, the CSRF token and the sign-in redirect are exactly
// those of every other call); only the reading of the answer is different, because the body is a
// stream. A run belongs to the server, not to the connection: it goes on if the connection drops,
// can be read again from where it was cut (`streamRun`) and is stopped on purpose (`cancelRun`).

export type TurnBody = components['schemas']['TurnIn']
export type TurnChart = components['schemas']['ChartIn']

/** Reads a server-sent-events body to its end as events. Throws `AiStreamError` if a frame cannot
 *  be read. Closing the generator closes the body. */
async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<AiEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const parsed = parseFrames(buffer)
      buffer = parsed.rest
      yield* parsed.events
    }
    // a final frame the server did not end with a blank line is still a frame
    yield* parseFrames(buffer + decoder.decode() + '\n\n').events
  } finally {
    await reader.cancel().catch(() => undefined)
  }
}

/** The events of one new turn, in order, until the server ends the stream. Throws `ApiRequestError`
 *  if the server refuses the request before the stream starts (not signed in, a chart that does not
 *  exist, too many requests), and `AiStreamError` if a frame cannot be read. Aborting the signal
 *  ends THIS STREAM only: the run goes on until it ends or is stopped with `cancelRun`. */
export async function* streamTurn(body: TurnBody, signal: AbortSignal): AsyncGenerator<AiEvent> {
  const { data, error, response } = await api.POST('/api/v1/ai/turn', {
    body,
    parseAs: 'stream',
    signal,
  })
  if (!response.ok || !data) throw new ApiRequestError(normalizeApiError(error))
  yield* readEvents(data as ReadableStream<Uint8Array>)
}

/** The rest of a run that is already going (or has just ended): the events with a sequence above
 *  `after`, then each new one until it ends. Never starts a model run. Throws `ApiRequestError` if
 *  the run is gone (finished runs are kept five minutes) or is not this user's. */
export async function* streamRun(
  runId: string,
  after: number,
  signal: AbortSignal,
): AsyncGenerator<AiEvent> {
  const { data, error, response } = await api.GET('/api/v1/ai/runs/{run_id}/events', {
    params: { path: { run_id: runId }, query: { after } },
    parseAs: 'stream',
    signal,
  })
  if (!response.ok || !data) throw new ApiRequestError(normalizeApiError(error))
  yield* readEvents(data as ReadableStream<Uint8Array>)
}

/** Stops a run on the server: the model's stream is closed and no further tool runs. */
export async function cancelRun(runId: string): Promise<void> {
  const { response, error } = await api.POST('/api/v1/ai/runs/{run_id}/cancel', {
    params: { path: { run_id: runId } },
  })
  if (!response.ok) throw new ApiRequestError(normalizeApiError(error))
}
