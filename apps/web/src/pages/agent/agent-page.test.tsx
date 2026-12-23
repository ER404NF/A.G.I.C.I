import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { AgentPage } from './agent-page'

const status = (connected: boolean) => ({
  basis: 'graphics memory',
  chats: { limit: 3, in_use: 1 },
  browsers: {
    limit: 1,
    in_use: 0,
    engine: connected ? 'fury' : null,
    connected,
  },
  traders: { limit: 2, in_use: 1 },
})

describe('agent page', () => {
  it('shows what the agent may use and what it is using', async () => {
    mockApi({ 'GET /api/v1/agent/status': { status: 200, body: status(false) } })
    renderPage(<AgentPage />)
    expect(await screen.findByText('Chats')).toBeTruthy()
    expect(screen.getByLabelText('Chats in use').getAttribute('max')).toBe('3')
    expect(screen.getByLabelText('Chats in use').getAttribute('value')).toBe('1')
    expect(
      screen.getByText(/starting estimates based on this computer's graphics memory/),
    ).toBeTruthy()
  })

  it('says that traders are only prepared and the assistant is not a local model', async () => {
    mockApi({ 'GET /api/v1/agent/status': { status: 200, body: status(false) } })
    renderPage(<AgentPage />)
    expect(await screen.findByText('They do not trade in this version.')).toBeTruthy()
    expect(screen.getByLabelText('AI traders prepared').getAttribute('value')).toBe('1')
    expect(screen.getByText(/through NVIDIA with your own key/)).toBeTruthy()
  })

  it('says plainly that no browser engine is connected', async () => {
    mockApi({ 'GET /api/v1/agent/status': { status: 200, body: status(false) } })
    renderPage(<AgentPage />)
    expect(await screen.findByText('Not in this version')).toBeTruthy()
  })

  it('names the engine when one is connected', async () => {
    mockApi({ 'GET /api/v1/agent/status': { status: 200, body: status(true) } })
    renderPage(<AgentPage />)
    expect(await screen.findByText('Engine: fury')).toBeTruthy()
  })

  it('offers a retry when the status cannot be read', async () => {
    mockApi({ 'GET /api/v1/agent/status': 'network' })
    renderPage(<AgentPage />)
    expect(await screen.findByText('Agent status is unavailable')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy()
  })
})
