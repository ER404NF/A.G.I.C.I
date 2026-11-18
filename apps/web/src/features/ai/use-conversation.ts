import { useCallback, useEffect, useReducer, useRef } from 'react'
import { type AiEvent, AiStreamError } from '../../api/ai-events'
import { type TurnBody, cancelRun, streamRun, streamTurn } from '../../api/ai-turn'
import { ApiRequestError, type ApiErrorShape } from '../../api/client'
import { type ActiveRun, getActiveRun, setActiveRun } from './active-run'
import { INITIAL, type ConversationState, type Turn, isRunning, reduce } from './turn-state'

// One conversation on the page. It sends one turn at a time, can stop it, picks a run up again if
// the connection drops (M10.101), and turns every way a turn can end into a sentence the user can
// read. A run belongs to the server: closing the panel or losing the connection does not stop it,
// only Stop (or clearing the conversation) does, and reconnecting reads the SAME run from the last
// event seen, so a second model run is never started by accident and no event is shown twice.

const NETWORK_MESSAGE = 'Could not reach the server. Check your connection and try again.'
const UNREADABLE_MESSAGE = 'The reply could not be read. Nothing was changed.'
const LOST_MESSAGE =
  'The connection was lost and the answer could not be picked up again. It may still appear in your conversation.'

export const MAX_RECONNECTS = 5
export const RECONNECT_DELAY_MS = 400

export function describeFailure(shape: ApiErrorShape): string {
  if (shape.code === 'RATE_LIMITED') {
    const details = shape.details
    const wait =
      typeof details === 'object' && details !== null && 'retry_after_seconds' in details
        ? Number((details as { retry_after_seconds: unknown }).retry_after_seconds)
        : NaN
    return Number.isFinite(wait) && wait > 0
      ? `Too many requests. Try again in ${Math.ceil(wait)} seconds.`
      : 'Too many requests. Try again shortly.'
  }
  return shape.message
}

type TurnExtra = Omit<TurnBody, 'question'>

export interface Conversation {
  state: ConversationState
  running: boolean
  send: (question: string, extra?: TurnExtra | (() => Promise<TurnExtra>)) => Promise<void>
  /** Stops the turn in flight: the page stops reading and the server stops the run. */
  stop: () => void
  clear: () => void
  /** Replaces what is on screen with a stored conversation's turns (stopping a turn in flight). */
  load: (turns: Turn[]) => void
  /** Picks up a run that was still going when the panel was closed: shows its question and reads
   *  it from the start. A run the server no longer has leaves nothing behind. */
  resume: (run: ActiveRun) => Promise<void>
}

export interface ConversationOptions {
  /** How long to wait before picking a lost run up again (a test shortens it). */
  reconnectDelayMs?: number
}

interface ActiveTurn {
  controller: AbortController
  runId: string | null
  ended: boolean // the turn is over (answered, failed or stopped): nothing left to stop
  stopped: boolean // the user stopped it (as opposed to the page being left)
}

class ConnectionLost extends Error {}
class RunGone extends Error {}

type Start =
  | { kind: 'new'; extra: TurnExtra | (() => Promise<TurnExtra>) | undefined }
  | { kind: 'resume'; run: ActiveRun }

function isTerminal(event: AiEvent): boolean {
  return event.type === 'message.completed' || event.type === 'run.failed'
}

/** Waits, or ends early (with the abort) if the turn is stopped meanwhile. */
function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException('aborted', 'AbortError'))
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(new DOMException('aborted', 'AbortError'))
    }
    signal.addEventListener('abort', onAbort, { once: true })
  })
}

export function useConversation(options: ConversationOptions = {}): Conversation {
  const delay = options.reconnectDelayMs ?? RECONNECT_DELAY_MS
  const [state, dispatch] = useReducer(reduce, INITIAL)
  const active = useRef<ActiveTurn | null>(null)
  const counter = useRef(0)

  // leaving the page stops READING; the run goes on and its answer is kept in the conversation
  useEffect(() => () => active.current?.controller.abort(), [])

  const drive = useCallback(
    async (question: string, start: Start) => {
      const id = `turn-${++counter.current}`
      const mine: ActiveTurn = {
        controller: new AbortController(),
        runId: null,
        ended: false,
        stopped: false,
      }
      const { signal } = mine.controller
      active.current = mine
      dispatch({ type: 'ask', id, question })

      let last = 0 // the highest sequence number handled: anything at or below it is a repeat
      let finished = false
      let failures = 0
      let conversationId: string | null = start.kind === 'resume' ? start.run.conversationId : null
      let heard = false // an event of the run has been handled
      // the run is no longer the one to pick up when the panel is reopened
      const forget = () => {
        const remembered = getActiveRun()
        if (remembered !== null && remembered.runId === mine.runId) setActiveRun(null)
      }

      const handle = (event: AiEvent) => {
        if (event.sequence !== undefined) {
          if (event.sequence <= last) return
          last = event.sequence
        }
        heard = true
        if (event.type === 'run.started') {
          mine.runId = event.run_id
          // remembered, so that a panel closed from here on can pick the run up when reopened
          setActiveRun({ runId: event.run_id, question, conversationId })
        }
        if (isTerminal(event)) {
          finished = true
          forget()
        }
        failures = 0 // it is getting somewhere
        dispatch({ type: 'event', id, event })
      }

      try {
        let source: AsyncGenerator<AiEvent>
        if (start.kind === 'resume') {
          mine.runId = start.run.runId
          source = streamRun(start.run.runId, 0, signal)
        } else {
          // what the turn needs from the page (a conversation to belong to, the chart) may take a
          // request of its own; if that fails the turn fails like any other
          const more = typeof start.extra === 'function' ? await start.extra() : start.extra
          conversationId = more?.conversation_id ?? null
          source = streamTurn({ ...more, question }, signal)
        }
        while (!finished) {
          try {
            for await (const event of source) handle(event)
            // a stream that ended without an answer or a failure of its own: the connection broke
            if (!finished) throw new ConnectionLost()
          } catch (error) {
            if (signal.aborted || finished) throw error
            // before the run was announced there is nothing to pick up again, and a frame that
            // cannot be read will not read better the second time
            const runId = mine.runId
            const retryable =
              error instanceof ConnectionLost ||
              error instanceof TypeError ||
              error instanceof ApiRequestError
            if (runId === null || !retryable) throw error
            if (error instanceof ApiRequestError && error.shape.code === 'RESOURCE_NOT_FOUND') {
              // the server no longer has the run; if it was one being resumed and nothing of it has
              // been seen, it has long finished and its answer is in the stored conversation
              throw start.kind === 'resume' && !heard ? new RunGone() : new ConnectionLost()
            }
            failures += 1
            if (failures > MAX_RECONNECTS) throw new ConnectionLost()
            await pause(delay * failures, signal)
            source = streamRun(runId, last, signal)
          }
        }
      } catch (error) {
        // leaving the page aborts the read without a stop: the run goes on and stays to be picked up
        if (!signal.aborted || mine.stopped) forget()
        if (error instanceof RunGone) {
          dispatch({ type: 'discard', id })
        } else if (signal.aborted) {
          dispatch({ type: 'stopped', id })
        } else if (error instanceof ConnectionLost) {
          dispatch({ type: 'failed', id, code: 'AI_CONNECTION_LOST', message: LOST_MESSAGE })
        } else if (error instanceof ApiRequestError) {
          dispatch({
            type: 'failed',
            id,
            code: error.shape.code,
            message: describeFailure(error.shape),
          })
        } else if (error instanceof AiStreamError) {
          dispatch({
            type: 'failed',
            id,
            code: 'AI_STREAM_UNREADABLE',
            message: UNREADABLE_MESSAGE,
          })
        } else {
          dispatch({ type: 'failed', id, code: 'NETWORK', message: NETWORK_MESSAGE })
        }
      }
      // `active` keeps the latest turn even after it ends, marked as over, so that stopping it
      // does nothing; a newer turn always replaces it
      mine.ended = true
    },
    [delay],
  )

  const send = useCallback(
    (question: string, extra?: TurnExtra | (() => Promise<TurnExtra>)) =>
      drive(question, { kind: 'new', extra }),
    [drive],
  )
  const resume = useCallback(
    (run: ActiveRun) => drive(run.question, { kind: 'resume', run }),
    [drive],
  )

  const stop = useCallback(() => {
    const current = active.current
    if (current === null || current.ended) return
    // the server owns the run, so it has to be told; the page then stops reading
    current.stopped = true
    if (current.runId !== null) void cancelRun(current.runId).catch(() => undefined)
    current.controller.abort()
  }, [])
  const clear = useCallback(() => {
    stop()
    dispatch({ type: 'clear' })
  }, [stop])

  const load = useCallback(
    (turns: Turn[]) => {
      stop()
      dispatch({ type: 'load', turns })
    },
    [stop],
  )

  return { state, running: isRunning(state), send, stop, clear, load, resume }
}
