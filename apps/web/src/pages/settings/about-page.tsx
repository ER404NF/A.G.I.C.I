import type { JSX, ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link } from 'react-router'
import { checkForUpdate, type UpdateCheck } from '../../api/github-releases'
import { Button } from '../../components/ui/button'
import { usePageTitle } from '../../hooks/use-page-title'
import { ISSUES_URL, PRODUCT_NAME, RELEASES_URL, REPOSITORY_URL } from '../../lib/product'
import { ROUTES } from '../../router/routes'
import { useSetupCheck } from '../../services/setup.service'
import { useSystemInfo } from '../../services/system.service'

function External({ href, children }: { href: string; children: ReactNode }): JSX.Element {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="font-semibold text-tp-accent underline"
    >
      {children}
    </a>
  )
}

function Card({ title, children }: { title: string; children: ReactNode }): JSX.Element {
  return (
    <section className="flex flex-col gap-2 rounded-tp-lg border border-tp-line bg-tp-panel p-4 text-sm text-tp-text-2">
      <h2 className="text-base font-semibold text-tp-text">{title}</h2>
      {children}
    </section>
  )
}

function UpdateAnswer({ answer }: { answer: UpdateCheck }): JSX.Element {
  switch (answer.kind) {
    case 'newer':
      return (
        <p>
          Version {answer.version} is available. <External href={RELEASES_URL}>Get it</External>
        </p>
      )
    case 'current':
      return <p>You have the newest version.</p>
    case 'none_published':
      return (
        <p>
          No finished release is listed yet. Test versions may be on the{' '}
          <External href={RELEASES_URL}>releases page</External>.
        </p>
      )
    case 'unavailable':
      return (
        <p>
          The check did not work. Look at the <External href={RELEASES_URL}>releases page</External>{' '}
          instead.
        </p>
      )
  }
}

export function AboutPage(): JSX.Element {
  usePageTitle('About')
  const info = useSystemInfo()
  const version = info.data?.version
  const setup = useSetupCheck()
  // credited only when the server really uses it
  const bitstamp =
    setup.data?.items.some(
      (item) => item.id === 'crypto' && item.state === 'READY' && /bitstamp/i.test(item.title),
    ) ?? false
  const update = useMutation({ mutationFn: (current: string) => checkForUpdate(current) })

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-2xl font-semibold text-tp-text">About {PRODUCT_NAME}</h1>

      <Card title="Version">
        <p className="text-tp-text">
          {version
            ? `${version} (beta)`
            : info.isError
              ? 'The version could not be read.'
              : 'Reading the version…'}
        </p>
        <div>
          <Button
            disabled={!version || update.isPending}
            onClick={() => version && update.mutate(version)}
          >
            {update.isPending ? 'Checking…' : 'Check for updates'}
          </Button>
        </div>
        <div role="status">{update.data && <UpdateAnswer answer={update.data} />}</div>
        <p className="text-xs text-tp-muted">
          The app asks GitHub only when you press the button. Nothing is downloaded or installed by
          itself.
        </p>
      </Card>

      <Card title="Please read">
        <p>
          All money in the app is virtual. No order is sent to a broker, and real-money trading is
          locked in this version. Practice results do not show what real trading would earn or lose.
        </p>
        <p>
          Nothing here is financial advice. Prices, news and figures can be late, missing or wrong.
          The AI can be wrong too: check what it says before you rely on it.
        </p>
        <p>The app is free and comes without any warranty.</p>
      </Card>

      <Card title="Your privacy">
        <p>
          The app has no telemetry and no account with us, and we run no server. Your sign-in, keys,
          wallets, drawings and notes stay on this computer.
        </p>
        <p>
          The app does contact the data services you use, for example Tiingo for currency pairs. If
          you add an NVIDIA key, your questions and the app data needed to answer them go to NVIDIA.
          Every service is listed in the{' '}
          <External href={`${REPOSITORY_URL}/blob/main/PRIVACY.md`}>privacy page</External>.
        </p>
      </Card>

      <Card title="Links">
        <ul className="ml-5 list-disc">
          <li>
            <External href={REPOSITORY_URL}>Website and source code</External>
          </li>
          <li>
            <External href={`${REPOSITORY_URL}/blob/main/docs/guide/README.md`}>
              User guide
            </External>
          </li>
          <li>
            <External href={ISSUES_URL}>Report a problem</External>. Never put a key or a password
            in a report.
          </li>
        </ul>
      </Card>

      <Card title="Where the data comes from">
        <p>
          {bitstamp && (
            <>
              Crypto prices: <External href="https://www.bitstamp.net">Bitstamp</External>.{' '}
            </>
          )}
          Currency pairs, only with your own free token:{' '}
          <External href="https://www.tiingo.com">Data sourced by Tiingo</External>.
        </p>
        <p>
          Every source is listed on the{' '}
          <Link to={ROUTES.settingsDataSources} className="font-semibold text-tp-accent underline">
            data sources page
          </Link>
          . These companies do not make or endorse this app.
        </p>
      </Card>

      <Card title="Licence and thanks">
        <p>
          {PRODUCT_NAME} is open source under the Apache License 2.0. The full text and the{' '}
          <External href={`${REPOSITORY_URL}/blob/main/NOTICE`}>notices</External> are also in the
          folder where the app is installed.
        </p>
        <p>
          The charts use TradingView Lightweight Charts™, © TradingView, Inc.{' '}
          <External href="https://www.tradingview.com/">tradingview.com</External>, under the Apache
          License 2.0. This app is not made or endorsed by TradingView.
        </p>
        <p>
          It also uses React, TanStack Query, React Router, Radix UI, Lucide icons, Python, FastAPI,
          SQLAlchemy and PostgreSQL, each under its own open source licence. The complete list is in
          the licenses folder of the installed app.
        </p>
      </Card>
    </div>
  )
}
