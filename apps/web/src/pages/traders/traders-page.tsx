import { useId, useState, type FormEvent, type JSX } from 'react'
import { Link } from 'react-router'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { ROUTES } from '../../router/routes'
import { useDemoWallets } from '../../services/demo.service'
import { useLocalAi } from '../../services/local-ai.service'
import {
  useCreateTrader,
  useRetirement,
  useRetiredTraders,
  useTraders,
  type Trader,
} from '../../services/traders.service'
import { HistoryList, RetireFlow } from './retire-flow'

const SELECT =
  'min-h-[var(--control-height-lg)] rounded-tp-md border border-tp-line-strong bg-tp-panel px-3 text-tp-text'

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'Could not reach the server. Nothing was changed.'
}

function NewTrader({
  usedWallets,
  full,
}: {
  usedWallets: Set<string>
  full: boolean
}): JSX.Element {
  const wallets = useDemoWallets()
  const local = useLocalAi()
  const create = useCreateTrader()
  const [name, setName] = useState('')
  const [walletId, setWalletId] = useState('')
  const [model, setModel] = useState('')
  const [playbook, setPlaybook] = useState('')
  const free = (wallets.data ?? []).filter((w) => !usedWallets.has(w.wallet_id))
  const models = local.data?.models ?? []
  const chosenWallet = walletId || free[0]?.wallet_id || ''
  const chosenModel = model || models.find((m) => m.recommended)?.tag || models[0]?.tag || ''
  const nameId = useId()
  const walletField = useId()
  const modelField = useId()
  const playId = useId()

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    await create
      .mutateAsync({ name, wallet_id: chosenWallet, model_tag: chosenModel, playbook })
      .then(() => {
        setName('')
        setPlaybook('')
      })
      .catch(() => undefined)
  }

  return (
    <form
      onSubmit={(e) => void submit(e)}
      aria-label="New AI trader"
      className="flex flex-col gap-3 rounded-tp-md border border-tp-line bg-tp-panel p-4"
    >
      <h2 className="font-semibold text-tp-text">New AI trader</h2>
      {full && (
        <p className="text-sm text-tp-text-2">
          This computer is at its limit. Retire a trader to make room.
        </p>
      )}
      {!full && free.length === 0 && wallets.data && (
        <p className="text-sm text-tp-text-2">
          {wallets.data.length === 0
            ? 'A trader needs a virtual wallet, and there is none yet.'
            : 'Every wallet already has a trader.'}{' '}
          <Link to={ROUTES.demo} className="font-semibold text-tp-accent underline">
            Add a wallet
          </Link>{' '}
          first.
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <Field id={nameId} label="Name">
          <Input id={nameId} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field id={walletField} label="Wallet">
          <select
            id={walletField}
            className={SELECT}
            value={chosenWallet}
            onChange={(e) => setWalletId(e.target.value)}
            disabled={free.length === 0}
          >
            {free.length === 0 && (
              <option value="">{wallets.isPending ? 'Loading…' : 'No free wallet'}</option>
            )}
            {free.map((w) => (
              <option key={w.wallet_id} value={w.wallet_id}>
                {w.name}
              </option>
            ))}
          </select>
        </Field>
        <Field id={modelField} label="Model">
          <select
            id={modelField}
            className={SELECT}
            value={chosenModel}
            onChange={(e) => setModel(e.target.value)}
            disabled={models.length === 0}
          >
            {models.length === 0 && (
              <option value="">{local.isPending ? 'Loading…' : 'No model found'}</option>
            )}
            {models.map((m) => (
              <option key={m.tag} value={m.tag}>
                {m.name}
                {m.recommended ? ' (recommended)' : ''}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <Field id={playId} label="Playbook (optional)" hint="How this trader should behave.">
        <textarea
          id={playId}
          rows={3}
          className="w-full rounded-tp-md border border-tp-line-strong bg-tp-panel p-3 text-sm text-tp-text"
          value={playbook}
          onChange={(e) => setPlaybook(e.target.value)}
        />
      </Field>
      {(wallets.isError || local.isError) && (
        <p role="alert" className="text-sm text-tp-danger">
          The wallets or models could not be loaded.{' '}
          <button
            type="button"
            className="font-semibold underline"
            onClick={() => {
              void wallets.refetch()
              void local.refetch()
            }}
          >
            Try again
          </button>
        </p>
      )}
      {create.isError && (
        <p role="alert" className="text-sm text-tp-danger">
          {message(create.error)}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          type="submit"
          variant="primary"
          disabled={full || !name.trim() || !chosenWallet || !chosenModel || create.isPending}
        >
          Create trader
        </Button>
        <p className="text-sm text-tp-text-2">
          It is saved, but it does not trade in this version.
        </p>
      </div>
    </form>
  )
}

function TraderCard({ trader, onRetire }: { trader: Trader; onRetire: () => void }): JSX.Element {
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 rounded-tp-md border border-tp-line p-3">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-semibold text-tp-text">
          {trader.name} <span className="font-normal text-tp-muted">· Prepared, not trading</span>
        </p>
        <p className="text-sm text-tp-text-2">
          Wallet {trader.wallet_name} · {trader.model_name}
        </p>
        {trader.playbook && <p className="tp-wrap text-xs text-tp-muted">{trader.playbook}</p>}
      </div>
      <div data-plain className="flex gap-2">
        <Button onClick={onRetire}>Retire</Button>
      </div>
    </li>
  )
}

function RetiredRow({ trader }: { trader: Trader }): JSX.Element {
  const [open, setOpen] = useState(false)
  const record = useRetirement(open ? trader.trader_id : null)
  return (
    <li className="rounded-tp-md border border-tp-line p-3">
      <div className="flex items-center justify-between gap-3">
        <span className="text-sm text-tp-text">
          {trader.name} · retired · wallet {trader.wallet_name}
        </span>
        <Button onClick={() => setOpen(!open)}>{open ? 'Hide record' : 'Show record'}</Button>
      </div>
      {open && record.isPending && <Skeleton className="mt-3 h-24" />}
      {open && record.isError && (
        <p role="alert" className="mt-3 text-sm text-tp-danger">
          {message(record.error)}
        </p>
      )}
      {open && record.data && (
        <div className="mt-3 flex flex-col gap-3">
          <HistoryList history={record.data.history} />
          <p className="tp-wrap text-sm text-tp-text">
            <span className="font-semibold">Lessons: </span>
            {record.data.lessons}
          </p>
          <p className="tp-wrap text-sm text-tp-text">
            <span className="font-semibold">Playbook: </span>
            {record.data.playbook_after || '(empty)'}
          </p>
        </div>
      )}
    </li>
  )
}

export function TradersPage(): JSX.Element {
  usePageTitle('AI traders')
  const traders = useTraders()
  const retired = useRetiredTraders()
  const [retiring, setRetiring] = useState<Trader | null>(null)
  const used = new Set((traders.data?.traders ?? []).map((t) => t.wallet_id))

  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">AI traders</h1>
      <p className="rounded-tp-md border border-tp-line-strong px-3 py-2 text-sm font-semibold text-tp-text">
        You can prepare an AI trader here, but it does not trade in this version. None of them is
        running.
      </p>
      <p className="text-sm text-tp-text-2">
        PAPER · each trader gets its own virtual wallet, and nothing here is sent to a broker. An AI
        can be wrong, so the wallet&apos;s limits stay in your hands.
      </p>
      {traders.isPending && <Skeleton className="h-24" />}
      {traders.isError && (
        <ErrorState
          title="AI traders are unavailable"
          action={<Button onClick={() => void traders.refetch()}>Try again</Button>}
        />
      )}
      {traders.data && (
        <>
          <p className="text-sm text-tp-text-2">
            {traders.data.live} of {traders.data.limit} traders prepared on this computer.
          </p>
          {traders.data.traders.length === 0 && (
            <p className="text-sm text-tp-text-2">
              No AI traders yet. Prepare the first one below.
            </p>
          )}
          <ul className="flex flex-col gap-2">
            {traders.data.traders.map((t) => (
              <TraderCard key={t.trader_id} trader={t} onRetire={() => setRetiring(t)} />
            ))}
          </ul>
          {retiring && <RetireFlow trader={retiring} onClose={() => setRetiring(null)} />}
          <NewTrader usedWallets={used} full={traders.data.live >= traders.data.limit} />
        </>
      )}
      {retired.data && retired.data.traders.length > 0 && (
        <section aria-label="Retired traders" className="flex flex-col gap-2">
          <h2 className="font-semibold text-tp-text">Retired</h2>
          <ul className="flex flex-col gap-2">
            {retired.data.traders.map((t) => (
              <RetiredRow key={t.trader_id} trader={t} />
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
