import type { JSX } from 'react'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { KeyForm } from '../../features/setup/key-form'
import { TiingoCredit } from '../../features/setup/price-keys'
import { RestartNotice } from '../../features/setup/restart-notice'
import {
  useSetupCheck,
  useSetupKeys,
  type KeySet,
  type SetupItem as Item,
} from '../../services/setup.service'
import { LocalAiCard } from './local-ai-card'

const LABEL: Record<Item['state'], string> = {
  READY: 'Ready',
  NEEDS_ACTION: 'To do',
  NOT_BUILT: 'Not in this version',
}

// What the installed app shows that is not a line of `GET /setup`: keys the assistant can use.
const EXTRA_KEYS: Record<string, { title: string; about: string; steps: string[]; url: string }> = {
  ai_nvidia: {
    title: 'AI research assistant (NVIDIA)',
    about:
      'Unlocks: questions about your charts, news and company figures. Your questions and the data needed to answer them are sent to NVIDIA. The answers can be wrong.',
    steps: ['Create an API key in your own NVIDIA account.', 'Enter it here and save.'],
    url: 'https://build.nvidia.com',
  },
}

function OpenSite({ url }: { url: string }): JSX.Element {
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className="text-sm text-tp-accent underline"
    >
      Open {new URL(url).hostname}
    </a>
  )
}

function ExtraKeys({ keySet }: { keySet: KeySet }): JSX.Element | null {
  const extra = EXTRA_KEYS[keySet.id]
  if (!extra) return null
  const ready = keySet.fields.every((field) => field.configured)
  return (
    <li className="flex flex-col gap-2 rounded-tp-lg border border-tp-line bg-tp-panel p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold text-tp-text">{extra.title}</h2>
        <span className={`text-sm font-semibold ${ready ? 'text-tp-accent' : 'text-tp-text-2'}`}>
          {ready ? 'Key saved' : 'Optional'}
        </span>
      </div>
      <p className="text-sm text-tp-text">{extra.about}</p>
      {!ready && (
        <>
          <ol className="ml-5 list-decimal text-sm text-tp-text-2">
            {extra.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <p>
            <OpenSite url={extra.url} />
          </p>
        </>
      )}
      <KeyForm keySet={keySet} title={extra.title} />
    </li>
  )
}

function Connection({
  item,
  desktop,
  keySet,
}: {
  item: Item
  desktop: boolean
  keySet: KeySet | undefined
}): JSX.Element {
  return (
    <li className="flex flex-col gap-2 rounded-tp-lg border border-tp-line bg-tp-panel p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-semibold text-tp-text">{item.title}</h2>
        <span
          className={`text-sm font-semibold ${
            item.state === 'READY' ? 'text-tp-accent' : 'text-tp-text-2'
          }`}
        >
          {desktop && item.state === 'NEEDS_ACTION' && item.env_vars.length > 0
            ? 'Optional'
            : LABEL[item.state]}
        </span>
      </div>
      {/* a note that says "not in this version" is enough: nothing can be unlocked */}
      {!(desktop && item.state === 'NOT_BUILT' && item.note) && (
        <p className="text-sm text-tp-text">
          Unlocks: {item.unlocks} · {item.cost}
        </p>
      )}
      {item.note && <p className="text-sm text-tp-muted">{item.note}</p>}
      {item.state !== 'READY' && !(desktop && item.state === 'NOT_BUILT') && (
        <details open={item.state === 'NEEDS_ACTION'}>
          <summary className="tp-target cursor-pointer text-sm font-semibold text-tp-text">
            How to get it
          </summary>
          <ol className="ml-5 list-decimal text-sm text-tp-text-2">
            {item.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          {!desktop && item.env_vars.length > 0 && (
            <pre className="mt-2 overflow-x-auto rounded-tp-md border border-tp-line p-2 text-sm">
              {item.env_vars.map((name) => `${name}=`).join('\n')}
            </pre>
          )}
          {item.url && (
            <p className="mt-2">
              <OpenSite url={item.url} />
            </p>
          )}
        </details>
      )}
      {desktop && keySet && <KeyForm keySet={keySet} title={item.title} />}
      {desktop && item.id === 'forex' && <TiingoCredit />}
    </li>
  )
}

export function SetupCheck(): JSX.Element {
  usePageTitle('Setup check')
  const setup = useSetupCheck()
  const keys = useSetupKeys()
  const desktop = keys.data?.desktop ?? false
  const keySets = keys.data?.items ?? []
  // the built-in pairs are always there; only a failure to add them is worth a line
  const items = (setup.data?.items ?? []).filter(
    (item) => !(desktop && item.id === 'instruments' && item.state === 'READY'),
  )
  const shown = new Set(setup.data?.items.map((item) => item.id))
  return (
    <section aria-labelledby="setup-heading" className="flex flex-col gap-3">
      <h1 id="setup-heading" className="text-2xl font-semibold text-tp-text">
        Setup check
      </h1>
      <p className="text-sm text-tp-text-2">
        Each line unlocks something.{' '}
        {desktop
          ? 'Keys you enter are saved on this computer and never shown again. '
          : 'Keys are read from the app’s .env file and are never shown here. '}
        Do not paste a key into a chat or share it.
      </p>
      <RestartNotice />
      <LocalAiCard />
      {(setup.isPending || keys.isPending) && <Skeleton className="h-24" />}
      {keys.isError && (
        <p role="alert" className="text-sm text-tp-danger">
          The key forms could not be loaded.{' '}
          <button
            type="button"
            className="font-semibold underline"
            onClick={() => void keys.refetch()}
          >
            Try again
          </button>
        </p>
      )}
      {setup.isError && (
        <ErrorState
          title="The setup check could not run"
          action={<Button onClick={() => void setup.refetch()}>Try again</Button>}
        />
      )}
      {setup.data && !keys.isPending && (
        <>
          <ul className="flex flex-col gap-3">
            {items.map((item) => (
              <Connection
                key={item.id}
                item={item}
                desktop={desktop}
                keySet={keySets.find((set) => set.id === item.id)}
              />
            ))}
            {desktop &&
              keySets
                .filter((set) => !shown.has(set.id))
                .map((set) => <ExtraKeys key={set.id} keySet={set} />)}
          </ul>
          <Button
            className="self-start"
            onClick={() => {
              void setup.refetch()
              void keys.refetch()
            }}
          >
            Check again
          </Button>
        </>
      )}
    </section>
  )
}
