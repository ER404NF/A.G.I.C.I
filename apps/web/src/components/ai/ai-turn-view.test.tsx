import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AiCitation } from '../../api/ai-events'
import { citationAnchor, sourceTypeLabel } from '../../features/ai/citation-labels'
import type { Turn } from '../../features/ai/turn-state'
import { AiTurnView } from './ai-turn-view'

function citation(over: Partial<AiCitation> = {}): AiCitation {
  return {
    citation_id: 'C1',
    evidence_id: 'E1',
    source_type: 'filing',
    source_object_id: 'filing:1',
    source_url: 'https://www.sec.gov/Archives/x.htm',
    locator: '0000320193-27-000005',
    title: '10-K filed 2027-02-20',
    publisher: 'SEC',
    published_at: '2027-02-20T21:00:00Z',
    first_observed_at: '2027-02-20T21:00:30Z',
    ...over,
  }
}

function turn(over: Partial<Turn> = {}): Turn {
  return {
    id: 'turn-1',
    question: 'What did the filing say?',
    status: 'completed',
    steps: [],
    warnings: [],
    answer: '',
    citations: [],
    insufficientEvidence: false,
    failure: null,
    ...over,
  }
}

function view(t: Turn) {
  return render(
    <ul>
      <AiTurnView turn={t} />
    </ul>,
  )
}

describe('AiTurnView', () => {
  it('shows the question and the answer as text', () => {
    view(turn({ answer: 'It was strong.' }))
    expect(screen.getByText(/What did the filing say\?/)).toBeTruthy()
    expect(screen.getByText('It was strong.')).toBeTruthy()
  })

  it('never turns the question or the answer into markup', () => {
    const { container } = view(
      turn({
        question: '<img src=x onerror=alert(1)> **q**',
        answer: '<script>alert(2)</script> <b>bold</b>',
      }),
    )
    expect(container.querySelector('img, script, b')).toBeNull()
    expect(container.textContent).toContain('<img src=x onerror=alert(1)> **q**')
    expect(container.textContent).toContain('<script>alert(2)</script> <b>bold</b>')
  })

  it('shows a source marker as the number of its card and links to it', () => {
    view(turn({ answer: 'Revenue was 95 [E1].', citations: [citation()] }))
    const link = screen.getByRole('link', { name: 'Source 1' })
    expect(link.textContent).toBe('[1]')
    expect(link.getAttribute('href')).toBe(`#${citationAnchor('turn-1', 1)}`)
    const sources = screen.getByRole('list', { name: 'Sources' })
    expect(within(sources).getAllByRole('listitem')).toHaveLength(1)
    expect(sources.querySelector(`#${citationAnchor('turn-1', 1)}`)).toBeTruthy()
  })

  it('shows general knowledge as such', () => {
    view(turn({ answer: 'RSI runs from 0 to 100 [general].' }))
    expect(screen.getByText('(general knowledge)')).toBeTruthy()
  })

  it('leaves a marker it cannot match as written', () => {
    view(turn({ answer: 'Maybe [E9].' }))
    expect(screen.getByText(/Maybe \[E9\]\./)).toBeTruthy()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('says what the assistant checked in plain words and never names a tool', () => {
    view(
      turn({
        status: 'running',
        steps: [
          { callId: 'c1', tool: 'get_visible_bars', state: 'done' },
          { callId: 'c2', tool: 'get_news_events', state: 'running' },
          { callId: 'c3', tool: 'get_filing_list', state: 'failed' },
        ],
      }),
    )
    const steps = screen.getByRole('list', { name: 'What the assistant checked' })
    expect(
      within(steps)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Read price bars', 'Loading verified news…', 'Could not check filings'])
    expect(steps.textContent).not.toMatch(/get_/)
  })

  it('shows no list of checks and no list of sources when there are none', () => {
    view(turn({ answer: 'Plain.' }))
    expect(screen.queryByRole('list', { name: 'What the assistant checked' })).toBeNull()
    expect(screen.queryByRole('list', { name: 'Sources' })).toBeNull()
  })

  it('says it is working until an answer arrives', () => {
    view(turn({ status: 'running' }))
    expect(screen.getByRole('status').textContent).toBe('Working…')
  })

  it('does not say it is working once there is text', () => {
    view(turn({ status: 'running', answer: 'Partial' }))
    expect(screen.queryByText('Working…')).toBeNull()
  })

  it('says a turn was stopped', () => {
    view(turn({ status: 'stopped', answer: 'Part' }))
    expect(screen.getByText('Stopped.')).toBeTruthy()
    expect(screen.getByText('Part')).toBeTruthy()
  })

  it('shows a failure as an alert', () => {
    view(
      turn({
        status: 'failed',
        failure: {
          code: 'AI_NOT_CONFIGURED',
          message: 'The assistant is not connected to a model.',
        },
      }),
    )
    expect(screen.getByRole('alert').textContent).toBe('The assistant is not connected to a model.')
  })

  it('shows warnings in order', () => {
    view(
      turn({
        warnings: [
          { code: 'A', message: 'First note' },
          { code: 'B', message: 'Second note' },
        ],
      }),
    )
    expect(screen.getAllByRole('status').map((n) => n.textContent)).toEqual([
      'First note',
      'Second note',
    ])
  })

  it('says an insufficient-evidence answer is not a finding', () => {
    view(
      turn({
        answer: "I don't have enough verified project data to answer that.",
        insufficientEvidence: true,
      }),
    )
    expect(screen.getByText(/not a finding/)).toBeTruthy()
  })
})

describe('a source card', () => {
  it('shows what the server said about the source', () => {
    view(turn({ answer: 'x [E1]', citations: [citation()] }))
    const card = screen.getByRole('list', { name: 'Sources' })
    expect(card.textContent).toContain('10-K filed 2027-02-20')
    expect(card.textContent).toContain('Filing · SEC · 0000320193-27-000005')
    expect(card.textContent).toContain('Published 2027-02-20 21:00:00 UTC')
    expect(card.textContent).toContain('First seen 2027-02-20 21:00:30 UTC')
  })

  it('links an https address to a new tab without the opener', () => {
    view(turn({ citations: [citation()] }))
    const link = screen.getByRole('link', { name: /Open the source/ })
    expect(link.getAttribute('href')).toBe('https://www.sec.gov/Archives/x.htm')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it.each<[string | null, string]>([
    ['http://example.com/a', 'a plain http address'],
    ['javascript:alert(1)', 'a script address'],
    ['data:text/html,<b>x</b>', 'a data address'],
    ['/relative/path', 'a relative path'],
    ['not a url', 'garbage'],
    [null, 'no address'],
  ])('shows no link for %s (%s)', (url) => {
    view(turn({ citations: [citation({ source_url: url })] }))
    expect(screen.queryByRole('link', { name: /Open the source/ })).toBeNull()
  })

  it('falls back to the kind of source when there is no title, and omits what is missing', () => {
    view(
      turn({
        citations: [
          citation({
            title: null,
            publisher: null,
            locator: null,
            published_at: null,
            first_observed_at: null,
            source_url: null,
            source_type: 'market_bars',
          }),
        ],
      }),
    )
    const card = screen.getByRole('list', { name: 'Sources' })
    expect(card.textContent).toContain('Price bars')
    expect(card.textContent).not.toContain('Published')
    expect(card.textContent).not.toContain('First seen')
    expect(card.textContent).not.toContain('·')
  })

  it('numbers the cards in order', () => {
    view(
      turn({
        citations: [
          citation(),
          citation({ citation_id: 'C2', evidence_id: 'E2', title: 'Second source' }),
        ],
      }),
    )
    const items = within(screen.getByRole('list', { name: 'Sources' })).getAllByRole('listitem')
    expect(items.map((li) => li.id)).toEqual([
      citationAnchor('turn-1', 1),
      citationAnchor('turn-1', 2),
    ])
    expect(items[1]?.textContent).toContain('[2]')
  })
})

describe('labels', () => {
  it.each([
    ['market_bars', 'Price bars'],
    ['indicator', 'Indicator'],
    ['chart', 'Chart'],
    ['workspace', 'Chart'],
    ['instrument', 'Instrument'],
    ['drawing', 'Drawing'],
    ['fundamental', 'Company figure'],
    ['derived_fundamental', 'Derived figure'],
    ['filing', 'Filing'],
    ['news_event', 'News event'],
    ['news_item', 'News item'],
    ['scheduled_event', 'Scheduled event'],
    ['something_new', 'Source'],
  ])('calls %s %s', (type, label) => {
    expect(sourceTypeLabel(type)).toBe(label)
  })
})
