import { screen } from '@testing-library/react'
import type { JSX } from 'react'
import { describe, expect, it } from 'vitest'
import { mockApi } from '../../test/mock-api'
import { renderPage } from '../../test/render-page'
import {
  NoWalletPricesNotice,
  PriceKeyNotice,
  ReferenceMissingNotice,
  priceKindOf,
  TiingoCredit,
  usePriceKey,
  useWalletBlock,
  type PriceKind,
} from './price-keys'

const item = (id: string, state: string) => ({
  id,
  title: id,
  unlocks: '',
  cost: '',
  state,
  env_vars: [],
  steps: [],
  url: null,
  note: null,
})

function setup(desktop: boolean, forex = 'NEEDS_ACTION', crypto = true) {
  mockApi({
    'GET /api/v1/setup': {
      status: 200,
      body: {
        needs_action: 1,
        items: [item('forex', forex), ...(crypto ? [item('crypto', 'READY')] : [])],
      },
    },
    'GET /api/v1/setup/keys': { status: 200, body: { desktop, items: [] } },
  })
}

function Probe({ kind }: { kind: PriceKind }): JSX.Element {
  return (
    <>
      <p>state {usePriceKey(kind)}</p>
      <p>wallet {useWalletBlock(kind) ?? 'open'}</p>
      <PriceKeyNotice kind={kind} />
    </>
  )
}

describe('prices in the installed app', () => {
  it('crypto works without a key, in charts and in wallets', async () => {
    setup(true)
    renderPage(<Probe kind="crypto" />)
    expect(await screen.findByText('state ready')).toBeTruthy()
    expect(screen.getByText('wallet open')).toBeTruthy()
  })

  it('without a crypto source nothing promises crypto prices', async () => {
    setup(true, 'NEEDS_ACTION', false)
    const crypto = renderPage(<Probe kind="crypto" />)
    expect(await screen.findByText('Crypto prices are not in this version')).toBeTruthy()
    expect(screen.getByText(/wallet Crypto prices are not in this version/)).toBeTruthy()
    crypto.unmount()
    const stocks = renderPage(<Probe kind="stocks" />)
    expect(await screen.findByText('US stock prices are not in this version')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/crypto|BTC/i)
    stocks.unmount()
    renderPage(<NoWalletPricesNotice />)
    expect(await screen.findByText('Practice orders are not in this version')).toBeTruthy()
  })

  it('US stocks say "not in this version" and never ask for a key', async () => {
    setup(true)
    renderPage(<Probe kind="stocks" />)
    expect(await screen.findByText('US stock prices are not in this version')).toBeTruthy()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText(/wallet US stock prices are not in this version/)).toBeTruthy()
  })

  it('currency charts name the token, and wallets explain why the pair is refused', async () => {
    setup(true)
    renderPage(<Probe kind="currencies" />)
    const link = await screen.findByRole('link', { name: 'Add your Tiingo token' })
    expect(link.getAttribute('href')).toBe('/app/settings/setup')
    expect(screen.getByText(/does not save this data/)).toBeTruthy()
    expect(screen.getByText(/wallet Sorry, currency pairs cannot be used in wallets/)).toBeTruthy()
  })

  it('a saved token clears the notice but not the wallet rule', async () => {
    setup(true, 'READY')
    renderPage(<Probe kind="currencies" />)
    expect(await screen.findByText('state ready')).toBeTruthy()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText(/wallet Sorry/)).toBeTruthy()
  })

  it('a development checkout gets none of this', async () => {
    setup(false)
    renderPage(<Probe kind="stocks" />)
    expect(await screen.findByText('state ready')).toBeTruthy()
    expect(screen.getByText('wallet open')).toBeTruthy()
  })

  it('a missing reference rate leads to the currency chart that works', async () => {
    setup(true)
    const without = renderPage(<ReferenceMissingNotice pair />)
    expect(await screen.findByRole('link', { name: 'Add your Tiingo token' })).toBeTruthy()
    without.unmount()
    setup(true, 'READY')
    const withToken = renderPage(<ReferenceMissingNotice pair />)
    expect(await screen.findByText(/search for this pair again/)).toBeTruthy()
    withToken.unmount()
    renderPage(<ReferenceMissingNotice pair={false} />)
    expect(screen.getByText('These reference values are not in this version')).toBeTruthy()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('credits Tiingo with a link', () => {
    mockApi({})
    renderPage(<TiingoCredit />)
    const link = screen.getByRole('link', { name: 'Data sourced by Tiingo' })
    expect(link.getAttribute('href')).toBe('https://www.tiingo.com')
  })

  it('knows reference series need no key', () => {
    expect(priceKindOf('FX_REFERENCE_PAIR')).toBeNull()
    expect(priceKindOf('FX_SPOT_PAIR')).toBe('currencies')
    expect(priceKindOf('CRYPTO_SPOT_PAIR')).toBe('crypto')
    expect(priceKindOf('EQUITY_COMMON')).toBe('stocks')
  })
})
