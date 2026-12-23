import { useId, useState, type FormEvent, type JSX } from 'react'
import { Link } from 'react-router'
import { WalletTabs } from './wallet-tabs'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Skeleton } from '../../components/ui/skeleton'
import {
  NoWalletPricesNotice,
  priceKindOf,
  useCryptoPrices,
  useWalletBlock,
} from '../../features/setup/price-keys'
import { usePageTitle } from '../../hooks/use-page-title'
import { instrumentPath } from '../../router/routes'
import {
  useCancelDemoOrder,
  useCreateDemoWallet,
  useDemoQuote,
  useDemoWallet,
  useDemoWallets,
  useHaltDemoWallet,
  usePlaceDemoOrder,
  useSetDemoLimits,
  type DemoOrderBody,
  type DemoWalletDetail,
} from '../../services/demo.service'
import {
  apiInstrumentSearchAdapter,
  type InstrumentSearchAdapter,
  type InstrumentSearchResult,
} from '../../services/instrument-search.adapter'

const select =
  'min-h-[var(--control-height-lg)] rounded-tp-md border border-tp-line-strong bg-tp-panel px-3 text-tp-text'
const panel = 'flex flex-col gap-3 rounded-tp-md border border-tp-line bg-tp-panel p-4'

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'Could not reach the server. Nothing was changed.'
}

function Amount(props: {
  label: string
  value: string
  onChange: (value: string) => void
  hint?: string | undefined
}): JSX.Element {
  const id = useId()
  return (
    <Field id={id} label={props.label} hint={props.hint}>
      <Input
        id={id}
        inputMode="decimal"
        value={props.value}
        onChange={(event) => props.onChange(event.target.value.replace(',', '.'))}
      />
    </Field>
  )
}

function NewWallet({
  onCreated,
  onCancel,
}: {
  onCreated: (id: string) => void
  // absent when there is no wallet yet: then this form is all the page has
  onCancel?: (() => void) | undefined
}): JSX.Element {
  const create = useCreateDemoWallet()
  const [name, setName] = useState('Practice')
  const [balance, setBalance] = useState('10000')
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    const made = await create.mutateAsync({ name, balance }).catch(() => null)
    if (made) onCreated(made.wallet_id)
  }
  const nameId = useId()
  return (
    <form onSubmit={(e) => void submit(e)} className={panel} aria-label="New virtual wallet">
      <h2 className="font-semibold text-tp-text">New virtual wallet</h2>
      <p className="text-sm text-tp-text-2">
        A wallet holds practice money, never real money. Choose any amount.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field id={nameId} label="Name">
          <Input id={nameId} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Amount label="Starting amount (USD)" value={balance} onChange={setBalance} />
      </div>
      {create.isError && <p className="text-sm text-tp-danger">{message(create.error)}</p>}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          disabled={!name.trim() || !balance || create.isPending}
        >
          Create wallet
        </Button>
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  )
}

function Limits({ wallet }: { wallet: DemoWalletDetail }): JSX.Element {
  const save = useSetDemoLimits(wallet.wallet_id)
  const [leverage, setLeverage] = useState(wallet.leverage?.toString() ?? '')
  const [order, setOrder] = useState(wallet.max_order_value ?? '')
  const [loss, setLoss] = useState(wallet.max_daily_loss ?? '')
  return (
    <form
      className={panel}
      aria-label="Risk limits"
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate({
          leverage: Number(leverage),
          max_order_value: order,
          max_daily_loss: loss,
        })
      }}
    >
      <h2 className="font-semibold text-tp-text">Risk limits</h2>
      {!wallet.ready && (
        <p className="text-sm text-tp-text-2">Set all three before this wallet can trade.</p>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <Amount label="Leverage (1 to 500)" value={leverage} onChange={setLeverage} />
        <Amount label="Largest order (USD)" value={order} onChange={setOrder} />
        <Amount label="Daily loss limit (USD)" value={loss} onChange={setLoss} />
      </div>
      {save.isError && <p className="text-sm text-tp-danger">{message(save.error)}</p>}
      <Button type="submit" disabled={!leverage || !order || !loss || save.isPending}>
        Save limits
      </Button>
    </form>
  )
}

function Ticket({
  wallet,
  adapter,
}: {
  wallet: DemoWalletDetail
  adapter: InstrumentSearchAdapter
}): JSX.Element {
  const place = usePlaceDemoOrder(wallet.wallet_id)
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<InstrumentSearchResult[]>([])
  const [searchNote, setSearchNote] = useState<string | null>(null)
  const [instrument, setInstrument] = useState<InstrumentSearchResult | null>(null)
  const [type, setType] = useState<DemoOrderBody['order_type']>('MARKET')
  const [sizing, setSizing] = useState<'margin' | 'quantity'>('margin')
  const [size, setSize] = useState('')
  const [limit, setLimit] = useState('')
  const [stop, setStop] = useState('')
  const [stopLoss, setStopLoss] = useState('')
  const [takeProfit, setTakeProfit] = useState('')
  const quote = useDemoQuote(instrument?.instrumentId ?? null)
  const block = useWalletBlock(instrument ? priceKindOf(instrument.instrumentType) : null)
  const ids = { search: useId(), type: useId(), sizing: useId() }
  const needsLimit = type === 'LIMIT' || type === 'STOP_LIMIT'
  const needsStop = type === 'STOP' || type === 'STOP_LIMIT'
  const ready =
    wallet.ready &&
    instrument !== null &&
    block === null &&
    size !== '' &&
    (!needsLimit || limit !== '') &&
    (!needsStop || stop !== '')

  const missing = !wallet.ready
    ? 'Save the risk limits above first. Then you can buy and sell.'
    : instrument === null
      ? 'Search for an instrument and pick it to buy or sell.'
      : block !== null
        ? block
        : size === ''
          ? 'Enter an amount to buy or sell.'
          : !ready
            ? 'Enter the price for this order type.'
            : null

  async function search(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!query.trim()) return
    setSearchNote('Searching…')
    try {
      const found = await adapter.search(query.trim())
      setResults(found)
      setSearchNote(found.length === 0 ? 'Nothing found. Try another name.' : null)
    } catch {
      setResults([])
      setSearchNote('The search did not work. Try again.')
    }
  }

  function send(side: 'BUY' | 'SELL'): void {
    if (!instrument) return
    place.mutate({
      instrument_id: instrument.instrumentId,
      side,
      order_type: type,
      reduce_only: false,
      client_order_id: crypto.randomUUID(),
      ...(sizing === 'margin' ? { margin: size } : { quantity: size }),
      ...(needsLimit ? { limit_price: limit } : {}),
      ...(needsStop ? { stop_price: stop } : {}),
      ...(stopLoss ? { stop_loss: stopLoss } : {}),
      ...(takeProfit ? { take_profit: takeProfit } : {}),
    })
  }

  return (
    <section className={panel} aria-label="Order">
      <h2 className="font-semibold text-tp-text">Order · {wallet.name} (demo)</h2>
      <form onSubmit={(e) => void search(e)} className="flex items-end gap-2">
        <div className="grow">
          <Field id={ids.search} label="Instrument">
            <Input
              id={ids.search}
              value={query}
              aria-describedby={`${ids.search}-hint`}
              onChange={(e) => setQuery(e.target.value)}
            />
          </Field>
        </div>
        <Button type="submit" size="lg">
          Search
        </Button>
      </form>
      <p id={`${ids.search}-hint`} className="-mt-1.5 text-xs text-tp-muted">
        Priced in US dollars, for example BTC/USD
      </p>
      <p role="status" className={searchNote ? 'text-sm text-tp-text-2' : 'sr-only'}>
        {searchNote}
      </p>
      {results.length > 0 && (
        <ul className="flex flex-wrap gap-2">
          {results.map((result) => (
            <li key={result.instrumentId}>
              <Button
                variant="ghost"
                onClick={() => {
                  setInstrument(result)
                  setResults([])
                  setSearchNote(null)
                }}
              >
                {result.symbol}
                <span className="font-normal text-tp-text-2">{result.displayName}</span>
              </Button>
            </li>
          ))}
        </ul>
      )}
      {instrument && (
        <p className="text-tp-text" aria-live="polite">
          <Link
            className="font-semibold text-tp-accent underline"
            to={instrumentPath(instrument.instrumentId)}
          >
            {instrument.symbol}
          </Link>{' '}
          {quote.data?.fresh ? (
            <span className="tp-data">
              sell {quote.data.bid} · buy {quote.data.ask}
            </span>
          ) : block !== null ? null : (
            <span className="text-tp-muted">waiting for a live price</span>
          )}
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-3">
        <Field id={ids.type} label="Order type">
          <select
            id={ids.type}
            className={select}
            value={type}
            onChange={(e) => setType(e.target.value as DemoOrderBody['order_type'])}
          >
            <option value="MARKET">Market</option>
            <option value="LIMIT">Limit</option>
            <option value="STOP">Stop</option>
            <option value="STOP_LIMIT">Stop limit</option>
          </select>
        </Field>
        <Field id={ids.sizing} label="Size by">
          <select
            id={ids.sizing}
            className={select}
            value={sizing}
            onChange={(e) => setSizing(e.target.value as 'margin' | 'quantity')}
          >
            <option value="margin">My money (margin)</option>
            <option value="quantity">Quantity</option>
          </select>
        </Field>
        <Amount
          label={sizing === 'margin' ? 'Amount (USD)' : 'Quantity'}
          value={size}
          onChange={setSize}
          hint={
            sizing === 'margin' && wallet.leverage && size
              ? `position worth about ${(Number(size) * wallet.leverage).toLocaleString()} USD`
              : undefined
          }
        />
        {needsStop && <Amount label="Stop price" value={stop} onChange={setStop} />}
        {needsLimit && <Amount label="Limit price" value={limit} onChange={setLimit} />}
        <Amount label="Stop loss (optional)" value={stopLoss} onChange={setStopLoss} />
        <Amount label="Take profit (optional)" value={takeProfit} onChange={setTakeProfit} />
      </div>
      <p className="text-xs text-tp-muted">
        Leverage {wallet.leverage ? `1:${wallet.leverage}` : 'not set'} · free margin{' '}
        {wallet.free_margin} USD · fills are simulated from live quotes, without commissions.
      </p>
      {missing && <p className="text-sm text-tp-text-2">{missing}</p>}
      <div className="grid grid-cols-2 gap-3">
        <Button
          variant="primary"
          size="lg"
          disabled={!ready || place.isPending}
          onClick={() => send('BUY')}
        >
          Buy
        </Button>
        <Button size="lg" disabled={!ready || place.isPending} onClick={() => send('SELL')}>
          Sell
        </Button>
      </div>
      <p aria-live="polite" className="text-sm">
        {place.isError && <span className="text-tp-danger">{message(place.error)}</span>}
        {place.data?.status === 'REJECTED' && (
          <span className="text-tp-danger">Refused: {place.data.reject_detail}</span>
        )}
        {place.data?.status === 'FILLED' && (
          <span className="text-tp-text">
            Filled {place.data.quantity} {place.data.symbol} at {place.data.fill_price}
          </span>
        )}
        {place.data?.status === 'WORKING' && (
          <span className="text-tp-text">Order is waiting for its price.</span>
        )}
      </p>
    </section>
  )
}

function Holdings({ wallet }: { wallet: DemoWalletDetail }): JSX.Element {
  const close = usePlaceDemoOrder(wallet.wallet_id)
  const cancel = useCancelDemoOrder()
  const working = wallet.orders.filter((order) => order.status === 'WORKING')
  const past = wallet.orders.filter((order) => order.status !== 'WORKING').slice(0, 15)
  return (
    <>
      <section className={panel} aria-label="Positions">
        <h2 className="font-semibold text-tp-text">Positions</h2>
        {wallet.positions.length === 0 && <p className="text-tp-muted">No open positions.</p>}
        <ul className="flex flex-col gap-2">
          {wallet.positions.map((position) => (
            <li key={position.instrument_id} className="flex flex-wrap items-center gap-3">
              <span className="font-semibold text-tp-text">{position.symbol}</span>
              <span className="tp-data text-tp-text-2">
                {position.quantity.startsWith('-') ? 'short' : 'long'} {position.quantity} at{' '}
                {position.average_price} · now {position.price ?? '—'} · profit{' '}
                {position.unrealized} USD · margin {position.margin}
              </span>
              {position.stale && <span className="text-xs text-tp-muted">price not current</span>}
              <Button
                disabled={close.isPending}
                onClick={() =>
                  close.mutate({
                    instrument_id: position.instrument_id,
                    side: position.quantity.startsWith('-') ? 'BUY' : 'SELL',
                    order_type: 'MARKET',
                    quantity: position.quantity.replace('-', ''),
                    reduce_only: true,
                    client_order_id: crypto.randomUUID(),
                  })
                }
              >
                Close {position.symbol}
              </Button>
            </li>
          ))}
        </ul>
        {close.data?.status === 'REJECTED' && (
          <p role="alert" className="text-sm text-tp-danger">
            {close.data.reject_detail}
          </p>
        )}
        {close.isError && (
          <p role="alert" className="text-sm text-tp-danger">
            {message(close.error)}
          </p>
        )}
      </section>
      <section className={panel} aria-label="Orders">
        <h2 className="font-semibold text-tp-text">Orders</h2>
        {wallet.orders.length === 0 && <p className="text-tp-muted">No orders yet.</p>}
        <ul className="flex flex-col gap-2">
          {[...working, ...past].map((order) => (
            <li key={order.order_id} className="flex flex-wrap items-center gap-3 text-sm">
              <span className="font-semibold text-tp-text">
                {order.side} {order.quantity} {order.symbol}
              </span>
              <span className="text-tp-text-2">
                {order.order_type.replace('_', ' ').toLowerCase()} · {order.status.toLowerCase()}
                {order.fill_price && ` at ${order.fill_price}`}
                {order.limit_price && ` · limit ${order.limit_price}`}
                {order.stop_price && ` · stop ${order.stop_price}`}
                {order.reject_detail && ` · ${order.reject_detail}`}
              </span>
              {order.status === 'WORKING' && (
                <Button
                  disabled={cancel.isPending}
                  aria-label={`Cancel ${order.side} ${order.quantity} ${order.symbol}`}
                  onClick={() => cancel.mutate(order.order_id)}
                >
                  Cancel
                </Button>
              )}
            </li>
          ))}
        </ul>
        {cancel.isError && (
          <p role="alert" className="text-sm text-tp-danger">
            {message(cancel.error)}
          </p>
        )}
      </section>
    </>
  )
}

export function DemoPage({
  adapter = apiInstrumentSearchAdapter,
}: {
  adapter?: InstrumentSearchAdapter
}): JSX.Element {
  usePageTitle('Wallets')
  const wallets = useDemoWallets()
  const [chosen, setChosen] = useState<string | null>(null)
  const walletId = chosen ?? wallets.data?.[0]?.wallet_id ?? null
  const wallet = useDemoWallet(walletId)
  const halt = useHaltDemoWallet(walletId ?? '')
  // no order form while the server names no price source that wallets may use
  const canOrder = useCryptoPrices()
  const [adding, setAdding] = useState(false)
  const none = wallets.data?.length === 0
  const newWallet = wallets.data && (adding || none) && (
    <NewWallet
      onCreated={(id) => {
        setChosen(id)
        setAdding(false)
      }}
      onCancel={none ? undefined : () => setAdding(false)}
    />
  )

  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">Wallets</h1>
      <p className="rounded-tp-md border border-tp-line-strong px-3 py-2 text-sm font-semibold text-tp-text">
        PAPER · virtual money. Nothing here is sent to a broker.
      </p>
      <div data-plain className="flex flex-col gap-4">
        {wallets.isPending && <Skeleton className="h-24" />}
        {wallets.isError && (
          <ErrorState
            title="Wallets are unavailable"
            action={<Button onClick={() => void wallets.refetch()}>Try again</Button>}
          />
        )}
        {wallets.data && wallets.data.length > 0 && (
          <WalletTabs
            wallets={wallets.data}
            selectedId={walletId}
            onSelect={(id) => {
              setChosen(id)
              setAdding(false)
            }}
            onAdd={() => setAdding(true)}
          />
        )}
        <NoWalletPricesNotice />
        {newWallet}
        {walletId !== null && wallet.isPending && <Skeleton className="h-40" />}
        {walletId !== null && wallet.isError && (
          <ErrorState
            title="This wallet could not be loaded"
            description={wallet.data ? 'The numbers below may be out of date.' : undefined}
            action={<Button onClick={() => void wallet.refetch()}>Try again</Button>}
          />
        )}
        {wallet.data && (
          <>
            <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {[
                ['Equity', wallet.data.equity],
                ['Balance', wallet.data.balance],
                ['Used margin', wallet.data.used_margin],
                ['Today', wallet.data.today],
              ].map(([label, value]) => (
                <div key={label} className="rounded-tp-md border border-tp-line p-3">
                  <dt className="text-xs text-tp-muted">{label} (USD)</dt>
                  <dd className="tp-data text-lg text-tp-text">{value}</dd>
                </div>
              ))}
            </dl>
            {canOrder && (
              <>
                <Button disabled={halt.isPending} onClick={() => halt.mutate(!wallet.data.halted)}>
                  {wallet.data.halted ? 'Resume trading' : 'Stop all new orders'}
                </Button>
                {halt.isError && (
                  <p role="alert" className="text-sm text-tp-danger">
                    {message(halt.error)}
                  </p>
                )}
                {wallet.data.halted && (
                  <p className="text-sm font-semibold text-tp-danger">
                    New orders are stopped. You can still close positions.
                  </p>
                )}
              </>
            )}
            <Limits key={wallet.data.wallet_id} wallet={wallet.data} />
            {canOrder && (
              <Ticket key={`t-${wallet.data.wallet_id}`} wallet={wallet.data} adapter={adapter} />
            )}
            <Holdings wallet={wallet.data} />
          </>
        )}
      </div>
    </div>
  )
}
