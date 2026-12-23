import type { JSX } from 'react'
import { Link } from 'react-router'
import { ROUTES } from '../../router/routes'
import { useRestartNeeded, useSetupCheck, useSetupKeys } from '../../services/setup.service'
import { RestartNotice } from './restart-notice'

// Which prices the installed app has: currency pairs with the user's own free Tiingo token, US stocks
// not in this version, and crypto only when the server lists a working source for it. A development
// checkout has other sources and gets none of these notices.
export type PriceKind = 'stocks' | 'currencies' | 'crypto'

// eslint-disable-next-line react-refresh/only-export-components
export function priceKindOf(instrumentType: string): PriceKind | null {
  if (instrumentType === 'FX_SPOT_PAIR') return 'currencies'
  if (instrumentType.startsWith('CRYPTO')) return 'crypto'
  // reference series are daily values, not prices with a key
  if (instrumentType === 'FX_REFERENCE_PAIR' || instrumentType.startsWith('TREASURY')) return null
  return 'stocks'
}

export type PriceKeyState = 'ready' | 'needs_key' | 'no_source' | 'restart' | 'unknown'

/** Whether crypto has a price source here. False until the server says so: nothing is promised. */
// eslint-disable-next-line react-refresh/only-export-components
export function useCryptoPrices(): boolean {
  const setup = useSetupCheck()
  const keys = useSetupKeys()
  if (keys.data?.desktop === false) return true
  return setup.data?.items.some((item) => item.id === 'crypto' && item.state === 'READY') ?? false
}

/** What stands between the user and prices of this kind. */
// eslint-disable-next-line react-refresh/only-export-components
export function usePriceKey(kind: PriceKind | null): PriceKeyState {
  const setup = useSetupCheck()
  const keys = useSetupKeys()
  const restart = useRestartNeeded()
  const crypto = useCryptoPrices()
  if (kind === null || keys.data?.desktop === false) return 'ready'
  if (!setup.data || !keys.data) return 'unknown'
  if (kind === 'crypto') return crypto ? 'ready' : 'no_source'
  if (kind === 'stocks') return 'no_source'
  const saved = setup.data.items.some((item) => item.id === 'forex' && item.state === 'READY')
  if (!saved) return 'needs_key'
  return restart ? 'restart' : 'ready'
}

/** Why an instrument cannot be traded in a virtual wallet in the installed app, or null. */
// eslint-disable-next-line react-refresh/only-export-components
export function useWalletBlock(kind: PriceKind | null): string | null {
  const keys = useSetupKeys()
  const crypto = useCryptoPrices()
  if (!keys.data?.desktop) return null
  const instead = crypto ? ' For practice orders, pick a crypto pair such as BTC/USD.' : ''
  if (kind === 'currencies') {
    return `Sorry, currency pairs cannot be used in wallets or by AI traders in this version. You can look at their charts.${instead}`
  }
  if (kind === 'stocks') {
    return `US stock prices are not in this version, so stocks cannot be bought or sold.${instead}`
  }
  if (kind === 'crypto' && !crypto) {
    return 'Crypto prices are not in this version, so crypto cannot be bought or sold.'
  }
  return null
}

const PANEL =
  'flex flex-col gap-3 rounded-tp-lg border border-tp-line-strong bg-tp-panel p-4 text-sm text-tp-text-2'

/** In place of a chart that can have no prices: says why. Shows nothing when nothing is missing. */
export function PriceKeyNotice({ kind }: { kind: PriceKind | null }): JSX.Element | null {
  const state = usePriceKey(kind)
  const crypto = useCryptoPrices()
  if (state === 'restart') return <RestartNotice />
  if (state === 'no_source') {
    return (
      <div className={PANEL}>
        <p className="font-semibold text-tp-text">
          {kind === 'crypto' ? 'Crypto' : 'US stock'} prices are not in this version
        </p>
        <p>
          You can still save it to a watchlist.
          {crypto && ' Crypto prices work without a key.'}
        </p>
      </div>
    )
  }
  if (state !== 'needs_key') return null
  return (
    <div className={PANEL}>
      <p className="font-semibold text-tp-text">Currency charts need your own free Tiingo token</p>
      <p>
        Currency pairs show prices once the token is saved. The app does not save this data. Wallets
        and AI traders cannot use currency pairs in this version.
      </p>
      <Link
        to={ROUTES.settingsSetup}
        className="tp-target inline-flex items-center self-start rounded-tp-md bg-tp-accent px-4 font-semibold text-tp-on-accent"
      >
        Add your Tiingo token
      </Link>
    </div>
  )
}

/**
 * In place of a daily reference series (ECB rates, Treasury values): the installed app does not
 * collect them. For a currency it names the way that does work, because a search for EUR/USD finds
 * the reference series first.
 */
export function ReferenceMissingNotice({ pair }: { pair: boolean }): JSX.Element {
  const state = usePriceKey('currencies')
  if (pair && state === 'restart') return <RestartNotice />
  return (
    <div className={PANEL}>
      <p className="font-semibold text-tp-text">
        {pair ? 'Daily reference rates' : 'These reference values'} are not in this version
      </p>
      {pair && state === 'needs_key' && (
        <>
          <p>For a chart of this currency pair, add your own free Tiingo token.</p>
          <Link
            to={ROUTES.settingsSetup}
            className="tp-target inline-flex items-center self-start rounded-tp-md bg-tp-accent px-4 font-semibold text-tp-on-accent"
          >
            Add your Tiingo token
          </Link>
        </>
      )}
      {pair && state === 'ready' && (
        <p>
          For a chart, search for this pair again and pick the entry that is not an “ECB reference
          rate”.
        </p>
      )}
    </div>
  )
}

/** Tiingo asks for this credit wherever its data is on screen. */
export function TiingoCredit(): JSX.Element {
  return (
    <p className="text-sm text-tp-text-2">
      <a
        href="https://www.tiingo.com"
        target="_blank"
        rel="noopener noreferrer"
        className="font-semibold text-tp-accent underline"
      >
        Data sourced by Tiingo
      </a>
      . The app does not save this data. Wallets and AI traders cannot use currency pairs in this
      version.
    </p>
  )
}

/** On the wallets page while nothing there can have a price, so nobody looks for the reason. */
export function NoWalletPricesNotice(): JSX.Element | null {
  const setup = useSetupCheck()
  const keys = useSetupKeys()
  const crypto = useCryptoPrices()
  if (crypto) return null
  if (setup.isError || keys.isError) {
    return (
      <p role="status" className="text-sm text-tp-text-2">
        The app could not check its price sources, so orders are off for now.{' '}
        <button
          type="button"
          className="font-semibold text-tp-accent underline"
          onClick={() => {
            void setup.refetch()
            void keys.refetch()
          }}
        >
          Try again
        </button>
      </p>
    )
  }
  if (!keys.data?.desktop || !setup.data) return null
  return (
    <div className={PANEL}>
      <p className="font-semibold text-tp-text">Practice orders are not in this version</p>
      <p>
        There is no price source that wallets may use yet. You can make a virtual wallet and set its
        limits, but not buy or sell in it.
      </p>
    </div>
  )
}
