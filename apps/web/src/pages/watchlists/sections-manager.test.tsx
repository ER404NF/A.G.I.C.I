import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { SectionsManager } from './sections-manager'

const layout = (over: Record<string, unknown> = {}) => ({
  sections: [{ section_id: 's1', name: 'Crypto', position: 1, instrument_ids: ['i1'] }],
  unsectioned_instrument_ids: ['i2'],
  max_sections: 20,
  max_name_length: 60,
  ...over,
})

const items = [
  { instrument_id: 'i1', symbol: 'BTC-USD' },
  { instrument_id: 'i2', symbol: 'AAPL' },
]

function show(extra: Record<string, unknown> = {}) {
  const calls = mockApi({
    'GET /api/v1/watchlists/w1/sections': { status: 200, body: layout() },
    ...(extra as Record<string, never>),
  })
  renderPage(<SectionsManager watchlistId="w1" name="Main" items={items} />)
  return calls
}

describe('watchlist sections', () => {
  it('asks the server nothing until it is opened', () => {
    const calls = show()
    expect(calls).toHaveLength(0)
  })

  it('lists the sections and the section of each instrument', async () => {
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Sections of Main' }))
    expect(await screen.findByRole('button', { name: 'Rename section Crypto' })).toBeTruthy()
    expect((screen.getByLabelText('Section for BTC-USD') as HTMLSelectElement).value).toBe('s1')
    expect((screen.getByLabelText('Section for AAPL') as HTMLSelectElement).value).toBe('')
  })

  it('adds a section', async () => {
    const calls = show({
      'POST /api/v1/watchlists/w1/sections': { status: 201, body: layout() },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Sections of Main' }))
    await userEvent.type(await screen.findByLabelText('New section name'), 'Forex')
    await userEvent.click(screen.getByRole('button', { name: 'Add section' }))
    const post = calls.find((c) => c.method === 'POST')
    expect(await post?.request.json()).toEqual({ name: 'Forex' })
  })

  it('moves an instrument into a section, and back out', async () => {
    const calls = show({
      'PUT /api/v1/watchlists/w1/sections/assign': { status: 200, body: layout() },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Sections of Main' }))
    await userEvent.selectOptions(await screen.findByLabelText('Section for AAPL'), 's1')
    await userEvent.selectOptions(screen.getByLabelText('Section for BTC-USD'), '')
    const bodies = await Promise.all(
      calls.filter((c) => c.method === 'PUT').map((c) => c.request.json()),
    )
    expect(bodies).toEqual([
      { instrument_id: 'i2', section_id: 's1' },
      { instrument_id: 'i1', section_id: null },
    ])
  })

  it('shows the refusal for a name that is already used', async () => {
    show({
      'POST /api/v1/watchlists/w1/sections': {
        status: 409,
        body: {
          error: {
            code: 'CONFLICT',
            message: 'this watchlist already has a section with that name',
          },
        },
      },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Sections of Main' }))
    await userEvent.type(await screen.findByLabelText('New section name'), 'crypto')
    await userEvent.click(screen.getByRole('button', { name: 'Add section' }))
    expect((await screen.findByRole('alert')).textContent).toContain('already has a section')
  })

  it('deletes a section', async () => {
    const calls = show({
      'DELETE /api/v1/watchlists/w1/sections/s1': {
        status: 200,
        body: layout({ sections: [], unsectioned_instrument_ids: ['i1', 'i2'] }),
      },
    })
    await userEvent.click(screen.getByRole('button', { name: 'Sections of Main' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Delete section Crypto' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
  })
})
