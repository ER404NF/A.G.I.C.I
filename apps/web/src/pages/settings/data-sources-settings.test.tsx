import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import { DataSourcesSettings } from './data-sources-settings'

describe('data sources', () => {
  it('lists the downloaded instrument lists only where there are any', async () => {
    const show = (desktop: boolean) => {
      const calls = mockApi({
        'GET /api/v1/setup/keys': { status: 200, body: { desktop, items: [] } },
      })
      return { calls, page: renderPage(<DataSourcesSettings />) }
    }
    const checkout = show(false)
    expect(await screen.findByRole('heading', { name: 'Instrument list sources' })).toBeTruthy()
    checkout.page.unmount()
    const installed = show(true)
    expect(await screen.findByText('Data-source status unavailable')).toBeTruthy()
    await waitFor(() =>
      expect(installed.calls.some((call) => call.path === '/api/v1/setup/keys')).toBe(true),
    )
    expect(screen.queryByRole('heading', { name: 'Instrument list sources' })).toBeNull()
  })
})
