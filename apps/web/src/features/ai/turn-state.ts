import type { AiCitation, AiEvent } from '../../api/ai-events'

// What the panel shows of a conversation, built only from the events of each turn (M10.51). Nothing
// here is the model's reasoning: there is none to show. Tool progress is a short user-safe
// sentence per tool (M10.53), never the arguments or the results.

export type StepState = 'running' | 'done' | 'failed'
export type TurnStatus = 'running' | 'completed' | 'failed' | 'stopped'

export interface ToolStep {
  callId: string
  tool: string
  state: StepState
}

export interface Notice {
  code: string
  message: string
}

export interface Turn {
  id: string
  question: string
  status: TurnStatus
  steps: ToolStep[]
  warnings: Notice[]
  answer: string
  citations: AiCitation[]
  insufficientEvidence: boolean
  failure: Notice | null
}

export interface ConversationState {
  turns: Turn[]
}

export type ConversationAction =
  | { type: 'ask'; id: string; question: string }
  | { type: 'event'; id: string; event: AiEvent }
  | { type: 'stopped'; id: string }
  | { type: 'failed'; id: string; code: string; message: string }
  | { type: 'clear' }
  | { type: 'load'; turns: Turn[] }
  | { type: 'discard'; id: string }

export const INITIAL: ConversationState = { turns: [] }

function update(
  state: ConversationState,
  id: string,
  change: (turn: Turn) => Turn,
): ConversationState {
  return { turns: state.turns.map((turn) => (turn.id === id ? change(turn) : turn)) }
}

function applyEvent(turn: Turn, event: AiEvent): Turn {
  switch (event.type) {
    case 'message.delta':
      return { ...turn, answer: turn.answer + event.text }
    case 'tool.requested':
      if (turn.steps.some((step) => step.callId === event.call_id)) return turn
      return {
        ...turn,
        steps: [...turn.steps, { callId: event.call_id, tool: event.tool, state: 'running' }],
      }
    case 'tool.completed':
      return {
        ...turn,
        steps: turn.steps.map((step) =>
          step.callId === event.call_id ? { ...step, state: event.ok ? 'done' : 'failed' } : step,
        ),
      }
    case 'warning':
      return { ...turn, warnings: [...turn.warnings, { code: event.code, message: event.message }] }
    case 'citation.added':
      if (turn.citations.some((c) => c.citation_id === event.citation.citation_id)) return turn
      return { ...turn, citations: [...turn.citations, event.citation] }
    case 'message.completed':
      // the completed message is the answer: what streamed before it is replaced, not added to
      return {
        ...turn,
        status: 'completed',
        answer: event.content,
        citations: event.citations,
        insufficientEvidence: event.insufficient_evidence,
      }
    case 'run.failed':
      // the server ends a run the user stopped with this code: that is a stop, not a failure
      return event.code === 'AI_RUN_CANCELLED'
        ? { ...turn, status: 'stopped' }
        : { ...turn, status: 'failed', failure: { code: event.code, message: event.message } }
    case 'run.started':
      return turn
  }
}

export function reduce(state: ConversationState, action: ConversationAction): ConversationState {
  switch (action.type) {
    case 'ask':
      return {
        turns: [
          ...state.turns,
          {
            id: action.id,
            question: action.question,
            status: 'running',
            steps: [],
            warnings: [],
            answer: '',
            citations: [],
            insufficientEvidence: false,
            failure: null,
          },
        ],
      }
    case 'event':
      // a turn that has ended takes no more events
      return update(state, action.id, (turn) =>
        turn.status === 'running' ? applyEvent(turn, action.event) : turn,
      )
    case 'stopped':
      return update(state, action.id, (turn) =>
        turn.status === 'running' ? { ...turn, status: 'stopped' } : turn,
      )
    case 'failed':
      return update(state, action.id, (turn) =>
        turn.status === 'running'
          ? { ...turn, status: 'failed', failure: { code: action.code, message: action.message } }
          : turn,
      )
    case 'clear':
      return INITIAL
    case 'load':
      // a stored conversation replaces whatever was on screen
      return { turns: action.turns }
    case 'discard':
      // a turn that turned out to be nothing (a run that is no longer there)
      return { turns: state.turns.filter((turn) => turn.id !== action.id) }
  }
}

export function isRunning(state: ConversationState): boolean {
  return state.turns.some((turn) => turn.status === 'running')
}

// M10.53: the user-safe sentence for each step of a turn.
const LABELS: Record<string, Record<StepState, string>> = {
  get_active_workspace: {
    running: 'Reading the open chart…',
    done: 'Read the open chart',
    failed: 'Could not read the open chart',
  },
  get_chart_snapshot: {
    running: 'Reading the open chart…',
    done: 'Read the open chart',
    failed: 'Could not read the open chart',
  },
  get_visible_bars: {
    running: 'Reading price bars…',
    done: 'Read price bars',
    failed: 'Could not read price bars',
  },
  get_indicator_values: {
    running: 'Calculating indicators…',
    done: 'Calculated indicators',
    failed: 'Could not calculate indicators',
  },
  get_drawing_objects: {
    running: 'Reading your drawings…',
    done: 'Read your drawings',
    failed: 'Could not read your drawings',
  },
  get_instrument_profile: {
    running: 'Looking up the instrument…',
    done: 'Looked up the instrument',
    failed: 'Could not look up the instrument',
  },
  get_fundamentals: {
    running: 'Reading company figures…',
    done: 'Read company figures',
    failed: 'Could not read company figures',
  },
  get_filing_list: {
    running: 'Checking filings…',
    done: 'Checked filings',
    failed: 'Could not check filings',
  },
  get_news_events: {
    running: 'Loading verified news…',
    done: 'Loaded verified news',
    failed: 'Could not load news',
  },
  get_event_sources: {
    running: 'Loading verified news…',
    done: 'Loaded verified news',
    failed: 'Could not load news',
  },
  get_scheduled_events: {
    running: 'Checking the calendar…',
    done: 'Checked the calendar',
    failed: 'Could not check the calendar',
  },
}

const FALLBACK: Record<StepState, string> = {
  running: 'Checking data…',
  done: 'Checked data',
  failed: 'Could not check data',
}

export function stepLabel(step: ToolStep): string {
  return (LABELS[step.tool] ?? FALLBACK)[step.state]
}
