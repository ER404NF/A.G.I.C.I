import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { MarketNotes } from './market-notes'

const note = (over: Record<string, unknown> = {}) => ({
  note_id: 'n1',
  text: 'Fed decides on Wednesday.',
  source: 'OWNER',
  instrument_id: null,
  news_id: null,
  created_at: '2026-12-20T10:00:00Z',
  dismissed: false,
  ...over,
})

describe('market notes', () => {
  it('lists notes and marks the news agent and its source', async () => {
    mockApi({
      'GET /api/v1/market-notes': {
        status: 200,
        body: {
          notes: [
            note(),
            note({ note_id: 'n2', text: 'Rates held.', source: 'NEWS_AGENT', news_id: 'x' }),
          ],
        },
      },
    })
    renderPage(<MarketNotes />)
    expect(await screen.findByText(/Fed decides on Wednesday/)).toBeTruthy()
    expect(screen.getByText(/news agent/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'source' })).toBeTruthy()
  })

  it('adds a note', async () => {
    const calls = mockApi({
      'GET /api/v1/market-notes': { status: 200, body: { notes: [] } },
      'POST /api/v1/market-notes': { status: 201, body: note() },
    })
    renderPage(<MarketNotes />)
    await userEvent.type(await screen.findByLabelText('New market note'), 'Watch oil.')
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    const post = calls.find((c) => c.method === 'POST')
    expect(await post?.request.json()).toEqual({ text: 'Watch oil.' })
  })

  it('hides a note instead of deleting it', async () => {
    const calls = mockApi({
      'GET /api/v1/market-notes': { status: 200, body: { notes: [note()] } },
      'PUT /api/v1/market-notes/n1/dismissed': { status: 200, body: note({ dismissed: true }) },
    })
    renderPage(<MarketNotes />)
    await userEvent.click(await screen.findByRole('button', { name: 'Hide note' }))
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.request.json()).toEqual({ dismissed: true })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('shows nothing when notes cannot be read', async () => {
    mockApi({ 'GET /api/v1/market-notes': 'network' })
    const { container } = renderPage(<MarketNotes />)
    await new Promise((r) => setTimeout(r, 50))
    expect(container.textContent).toBe('')
  })
})
