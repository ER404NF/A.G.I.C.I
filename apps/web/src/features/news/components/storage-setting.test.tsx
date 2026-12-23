import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../../test/mock-api'
import { renderPage } from '../../../test/render-page'
import { StorageSetting } from './storage-setting'

const storage = (days: number | null) => ({
  shrink_after_days: days,
  default_days: 2,
  choices: [1, 2, 7, 30, 90, 365],
  articles: 40,
  shown_short: 12,
})

describe('news storage setting', () => {
  it('shows the current choice, the counts and that nothing is deleted', async () => {
    mockApi({ 'GET /api/v1/news/storage': { status: 200, body: storage(2) } })
    renderPage(<StorageSetting />)
    const select = (await screen.findByLabelText(
      /Show articles as a short summary after/,
    )) as HTMLSelectElement
    expect(select.value).toBe('2')
    expect(screen.getByText(/Nothing is deleted/)).toBeTruthy()
    expect(
      screen.getByText('40 articles saved · 12 shown as a short summary right now.'),
    ).toBeTruthy()
  })

  it('saves a new number of days', async () => {
    const calls = mockApi({
      'GET /api/v1/news/storage': { status: 200, body: storage(2) },
      'PUT /api/v1/news/storage': { status: 200, body: storage(7) },
    })
    renderPage(<StorageSetting />)
    await userEvent.selectOptions(await screen.findByLabelText(/Show articles/), '7')
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.request.json()).toEqual({ shrink_after_days: 7 })
  })

  it('can turn shortening off', async () => {
    const calls = mockApi({
      'GET /api/v1/news/storage': { status: 200, body: storage(2) },
      'PUT /api/v1/news/storage': { status: 200, body: storage(null) },
    })
    renderPage(<StorageSetting />)
    await userEvent.selectOptions(await screen.findByLabelText(/Show articles/), 'never')
    const put = calls.find((c) => c.method === 'PUT')
    expect(await put?.request.json()).toEqual({ shrink_after_days: null })
  })
})
