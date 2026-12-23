import { ArrowLeft, ArrowRight, Pencil, Plus } from 'lucide-react'
import { useState, type FormEvent, type JSX } from 'react'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { Input } from '../../components/ui/input'
import {
  useArchivedDemoWallets,
  useArchiveDemoWallet,
  useRenameDemoWallet,
  useReorderDemoWallets,
  useRestoreDemoWallet,
  type DemoWallet,
} from '../../services/demo.service'

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'Could not reach the server. Nothing was changed.'
}

const ICON =
  'tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface disabled:opacity-40'

// The wallet tabs: one tab per wallet, the "+" at the end. Rename, move and archive act on the
// wallet that is open. Archiving hides a wallet and deletes nothing; it is refused while the
// wallet holds a position or a working order.
export function WalletTabs({
  wallets,
  selectedId,
  onSelect,
  onAdd,
}: {
  wallets: DemoWallet[]
  selectedId: string | null
  onSelect: (id: string) => void
  onAdd: () => void
}): JSX.Element {
  const rename = useRenameDemoWallet()
  const archive = useArchiveDemoWallet()
  const reorder = useReorderDemoWallets()
  const restore = useRestoreDemoWallet()
  const archived = useArchivedDemoWallets()
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')
  const [error, setError] = useState<string | null>(null)

  const index = wallets.findIndex((w) => w.wallet_id === selectedId)
  const current = index >= 0 ? wallets[index] : undefined

  async function run(action: () => Promise<unknown>): Promise<void> {
    setError(null)
    try {
      await action()
    } catch (caught) {
      setError(message(caught))
    }
  }

  function move(delta: -1 | 1): void {
    const ids = wallets.map((w) => w.wallet_id)
    const target = index + delta
    const [picked] = ids.splice(index, 1)
    if (picked === undefined || target < 0 || target > ids.length) return
    ids.splice(target, 0, picked)
    void run(() => reorder.mutateAsync(ids))
  }

  async function submitRename(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (!current) return
    await run(async () => {
      await rename.mutateAsync({ walletId: current.wallet_id, name })
      setEditing(false)
    })
  }

  return (
    <section aria-label="Wallets" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1">
        <div role="tablist" aria-label="Wallet tabs" className="flex flex-wrap items-center gap-1">
          {wallets.map((w) => (
            <button
              key={w.wallet_id}
              type="button"
              role="tab"
              aria-selected={w.wallet_id === selectedId}
              onClick={() => onSelect(w.wallet_id)}
              className="tp-target rounded-tp-md border border-tp-line-strong bg-tp-surface px-4 text-sm text-tp-text aria-selected:border-tp-accent aria-selected:font-semibold"
            >
              {w.name}
              {w.halted ? ' · stopped' : ''}
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-label="Add a wallet"
          onClick={onAdd}
          className={`${ICON} h-10 w-10 border border-dashed border-tp-line-strong`}
        >
          <Plus aria-hidden="true" className="h-5 w-5" />
        </button>
      </div>

      {current && (
        <div className="flex flex-wrap items-center gap-2">
          {editing ? (
            <form onSubmit={(e) => void submitRename(e)} className="flex items-center gap-2">
              <Input
                aria-label="Wallet name"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <Button type="submit" variant="primary" disabled={!name.trim() || rename.isPending}>
                Save name
              </Button>
              <Button onClick={() => setEditing(false)}>Cancel</Button>
            </form>
          ) : (
            <>
              <button
                type="button"
                aria-label="Rename wallet"
                className={`${ICON} h-10 w-10`}
                onClick={() => {
                  setName(current.name)
                  setEditing(true)
                }}
              >
                <Pencil aria-hidden="true" className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label="Move wallet left"
                disabled={index === 0 || reorder.isPending}
                className={`${ICON} h-10 w-10`}
                onClick={() => move(-1)}
              >
                <ArrowLeft aria-hidden="true" className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label="Move wallet right"
                disabled={index === wallets.length - 1 || reorder.isPending}
                className={`${ICON} h-10 w-10`}
                onClick={() => move(1)}
              >
                <ArrowRight aria-hidden="true" className="h-4 w-4" />
              </button>
              <Button
                disabled={archive.isPending}
                onClick={() => void run(() => archive.mutateAsync(current.wallet_id))}
              >
                Archive wallet
              </Button>
            </>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="text-sm text-tp-danger">
          {error}
        </p>
      )}

      {archived.data && archived.data.length > 0 && (
        <details>
          <summary className="tp-target cursor-pointer text-sm font-semibold text-tp-text">
            Archived wallets ({archived.data.length})
          </summary>
          <ul className="mt-2 flex flex-col gap-2">
            {archived.data.map((w) => (
              <li
                key={w.wallet_id}
                className="flex items-center justify-between gap-3 rounded-tp-md border border-tp-line p-3"
              >
                <span className="text-sm text-tp-text">
                  {w.name} · {w.equity} {w.currency}
                </span>
                <Button
                  disabled={restore.isPending}
                  onClick={() => void run(() => restore.mutateAsync(w.wallet_id))}
                >
                  Restore {w.name}
                </Button>
              </li>
            ))}
          </ul>
          <p className="mt-1 text-xs text-tp-muted">
            Archived wallets keep their money and history. Nothing is deleted.
          </p>
        </details>
      )}
    </section>
  )
}
