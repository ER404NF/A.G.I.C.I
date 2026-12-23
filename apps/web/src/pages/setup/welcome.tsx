import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type JSX } from 'react'
import { Link } from 'react-router'
import { queryKeys } from '../../api/query-keys'
import { Button } from '../../components/ui/button'
import { KeyForm } from '../../features/setup/key-form'
import { TiingoCredit } from '../../features/setup/price-keys'
import { RestartNotice } from '../../features/setup/restart-notice'
import { instrumentPath, ROUTES } from '../../router/routes'
import {
  apiInstrumentSearchAdapter,
  type InstrumentSearchResult,
} from '../../services/instrument-search.adapter'
import { useSetupKeys } from '../../services/setup.service'
import { CARD } from './setup-shared'

const HEADING = 'text-xl font-semibold text-tp-text outline-none'

// A step change moves the focus to its heading, so a screen reader hears where it is.
function StepHeading({ id, children }: { id: string; children: string }): JSX.Element {
  const heading = useRef<HTMLHeadingElement | null>(null)
  useEffect(() => heading.current?.focus(), [])
  return (
    <h2 id={id} ref={heading} tabIndex={-1} className={HEADING}>
      {children}
    </h2>
  )
}

function findEuroDollar(found: InstrumentSearchResult[]): InstrumentSearchResult | undefined {
  return found.find(
    (item) =>
      item.instrumentType === 'FX_SPOT_PAIR' && item.symbol.replace(/[^A-Z]/g, '') === 'EURUSD',
  )
}

const NEXT_LINK =
  'tp-target inline-flex items-center rounded-tp-md border border-tp-line-strong bg-tp-surface px-5 font-semibold text-tp-text'

const LINK = 'font-semibold text-tp-accent underline'

/** The only key a price needs. Skipping is fine: the chart page asks for the same token. */
function TokenStep({ onNext }: { onNext: () => void }): JSX.Element {
  const keys = useSetupKeys()
  const keySet = keys.data?.items.find((set) => set.id === 'forex')
  const saved = keySet?.fields.every((field) => field.configured) ?? false
  return (
    <section aria-labelledby="token-heading" className={`${CARD} flex flex-col gap-4`}>
      <StepHeading id="token-heading">Add your free Tiingo token</StepHeading>
      <p className="text-sm text-tp-text-2">
        Currency charts get their prices from Tiingo, with a token of your own. Create a free
        account at{' '}
        <a href="https://www.tiingo.com" target="_blank" rel="noopener noreferrer" className={LINK}>
          tiingo.com
        </a>
        , copy the API token from your account page, and save it here. You can also do this later.
      </p>
      {keySet && <KeyForm keySet={keySet} title="Tiingo token" />}
      {keys.isError && (
        <p role="alert" className="text-sm text-tp-danger">
          The form could not be loaded. You can add the token later under Setup check.
        </p>
      )}
      <RestartNotice />
      <TiingoCredit />
      <div className="border-t border-tp-line pt-4">
        <Button onClick={onNext}>{saved ? 'Next' : 'Skip for now'}</Button>
      </div>
    </section>
  )
}

function FirstThings(): JSX.Element {
  const pair = useQuery({
    queryKey: queryKeys.welcomePair,
    queryFn: async ({ signal }) =>
      findEuroDollar(await apiInstrumentSearchAdapter.search('EUR/USD', signal)) ?? null,
  })
  return (
    <section aria-labelledby="first-heading" className={`${CARD} flex flex-col gap-4`}>
      <StepHeading id="first-heading">Try these first</StepHeading>
      <RestartNotice />
      <div className="flex flex-wrap gap-3">
        <Link
          to={pair.data ? instrumentPath(pair.data.instrumentId) : ROUTES.app}
          className="tp-target inline-flex items-center rounded-tp-md bg-tp-accent px-5 font-semibold text-tp-on-accent"
        >
          {pair.data ? 'Open EUR/USD' : 'Search for a currency pair'}
        </Link>
        <Link to={ROUTES.news} className={NEXT_LINK}>
          Read the news
        </Link>
        <Link to={ROUTES.watchlists} className={NEXT_LINK}>
          Make a watchlist
        </Link>
      </div>
      <p className="text-sm text-tp-text-2">
        This version has 10 currency pairs. US stocks, crypto, practice orders in wallets and
        trading by AI are not in this version.
      </p>
    </section>
  )
}

/** The short welcome after the sign-in was created: what the app is, the token, first things to try. */
export function Welcome({ signedIn }: { signedIn: boolean }): JSX.Element {
  const [step, setStep] = useState<'about' | 'token' | 'first'>('about')
  if (step === 'token') return <TokenStep onNext={() => setStep('first')} />
  if (step === 'first') return <FirstThings />
  return (
    <section aria-labelledby="welcome-heading" className={`${CARD} flex flex-col gap-5`}>
      <StepHeading id="welcome-heading">Your sign-in is ready</StepHeading>
      <ul className="ml-5 list-disc text-sm text-tp-text-2">
        <li>
          <strong className="text-tp-text">All money here is virtual.</strong> No order goes to a
          broker, and real-money trading is locked in this version.
        </li>
        <li>
          <strong className="text-tp-text">This is not financial advice.</strong> Prices can be late
          or missing, and the AI can be wrong.
        </li>
        <li>Your data stays on this computer.</li>
      </ul>
      {signedIn ? (
        <Button variant="primary" size="lg" onClick={() => setStep('token')}>
          Next
        </Button>
      ) : (
        <p className="text-tp-text">
          <Link to={ROUTES.login} className="font-semibold text-tp-accent underline">
            Sign in now
          </Link>{' '}
          with the email and password you just chose.
        </p>
      )}
    </section>
  )
}
