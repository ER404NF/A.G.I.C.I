// The events of one assistant turn (M10.51), as the server sends them over server-sent events.
// The server is the only source of these shapes; this file reads them defensively, because a
// frame the page cannot understand must end the turn with a clear message, never crash the panel.

export interface AiCitation {
  citation_id: string
  evidence_id: string
  source_type: string
  source_object_id: string
  source_url: string | null
  locator: string | null
  title: string | null
  publisher: string | null
  published_at: string | null
  first_observed_at: string | null
}

// Every event of a run is numbered by the server (M10.100): 1, 2, 3 ... A page that reconnects
// says the last number it saw, and an event it has already handled is ignored. An event with no
// number (an older server) is simply not deduplicated.
export type AiEvent = AiEventBody & { sequence?: number }

type AiEventBody =
  | { type: 'run.started'; run_id: string }
  | { type: 'message.delta'; text: string }
  | { type: 'tool.requested'; call_id: string; tool: string }
  | { type: 'tool.completed'; call_id: string; tool: string; ok: boolean; reason: string | null }
  | { type: 'warning'; code: string; message: string }
  | { type: 'citation.added'; citation: AiCitation }
  | {
      type: 'message.completed'
      content: string
      finish_reason: string | null
      citations: AiCitation[]
      insufficient_evidence: boolean
    }
  | { type: 'run.failed'; code: string; message: string }

/** A frame that cannot be read as an event. */
export class AiStreamError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'AiStreamError'
  }
}

type Raw = Record<string, unknown>

function isRecord(value: unknown): value is Raw {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function text(value: unknown): string {
  if (typeof value !== 'string') throw new AiStreamError('A field of an event was not text.')
  return value
}

function textOrNull(value: unknown): string | null {
  if (value === null || value === undefined) return null
  return text(value)
}

function citation(value: unknown): AiCitation {
  if (!isRecord(value)) throw new AiStreamError('A citation was not an object.')
  return {
    citation_id: text(value.citation_id),
    evidence_id: text(value.evidence_id),
    source_type: text(value.source_type),
    source_object_id: text(value.source_object_id),
    source_url: textOrNull(value.source_url),
    locator: textOrNull(value.locator),
    title: textOrNull(value.title),
    publisher: textOrNull(value.publisher),
    published_at: textOrNull(value.published_at),
    first_observed_at: textOrNull(value.first_observed_at),
  }
}

/** One event from its parsed JSON; `null` for a type this page does not know (ignored, so the
 *  server can add events without breaking an older page). */
export function toEvent(raw: unknown): AiEvent | null {
  if (!isRecord(raw)) throw new AiStreamError('An event was not an object.')
  const body = toEventBody(raw)
  if (body === null) return null
  const sequence = raw.sequence
  return typeof sequence === 'number' && Number.isInteger(sequence) && sequence >= 1
    ? { ...body, sequence }
    : body
}

function toEventBody(raw: Raw): AiEventBody | null {
  switch (raw.type) {
    case 'run.started':
      return { type: 'run.started', run_id: text(raw.run_id) }
    case 'message.delta':
      return { type: 'message.delta', text: text(raw.text) }
    case 'tool.requested':
      return { type: 'tool.requested', call_id: text(raw.call_id), tool: text(raw.tool) }
    case 'tool.completed':
      return {
        type: 'tool.completed',
        call_id: text(raw.call_id),
        tool: text(raw.tool),
        ok: raw.ok === true,
        reason: textOrNull(raw.reason),
      }
    case 'warning':
      return { type: 'warning', code: text(raw.code), message: text(raw.message) }
    case 'citation.added':
      return { type: 'citation.added', citation: citation(raw.citation) }
    case 'message.completed':
      return {
        type: 'message.completed',
        content: text(raw.content),
        finish_reason: textOrNull(raw.finish_reason),
        citations: Array.isArray(raw.citations) ? raw.citations.map(citation) : [],
        insufficient_evidence: raw.insufficient_evidence === true,
      }
    case 'run.failed':
      return { type: 'run.failed', code: text(raw.code), message: text(raw.message) }
    default:
      return null
  }
}

/** The complete frames in `buffer` as events, and the unfinished tail to keep for the next chunk.
 *  A frame is blocks of `field: value` lines ended by a blank line; only `data:` carries meaning. */
export function parseFrames(buffer: string): { events: AiEvent[]; rest: string } {
  const normalized = buffer.replace(/\r\n/g, '\n')
  const blocks = normalized.split('\n\n')
  const rest = blocks.pop() ?? ''
  const events: AiEvent[] = []
  for (const block of blocks) {
    const data = block
      .split('\n')
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice('data:'.length).replace(/^ /, ''))
      .join('\n')
    if (data === '') continue
    let parsed: unknown
    try {
      parsed = JSON.parse(data)
    } catch {
      throw new AiStreamError('An event of the reply could not be read.')
    }
    const event = toEvent(parsed)
    if (event) events.push(event)
  }
  return { events, rest }
}
