import { useState, type JSX } from 'react'
import { ApiRequestError } from '../../api/client'
import { Button } from '../../components/ui/button'
import { Skeleton } from '../../components/ui/skeleton'
import {
  useRetireTrader,
  useRetirementReview,
  type Trader,
  type TraderReview,
} from '../../services/traders.service'

const FIELD =
  'w-full rounded-tp-md border border-tp-line-strong bg-tp-panel p-3 text-sm text-tp-text'

function message(error: unknown): string {
  return error instanceof ApiRequestError
    ? error.shape.message
    : 'Could not reach the server. Nothing was changed.'
}

export function HistoryList({ history }: { history: TraderReview['history'] }): JSX.Element {
  const rows: [string, string][] = [
    ['Started with', history.initial_balance],
    ['Now worth', history.equity],
    ['Result', history.result],
    ['Realized profit and loss', history.realized],
    [
      'Orders',
      `${history.orders} (${history.filled} filled, ${history.rejected} refused, ${history.canceled} canceled)`,
    ],
    ['Open positions', String(history.open_positions)],
    ['Working orders', String(history.working)],
  ]
  return (
    <dl className="grid gap-2 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label} className="rounded-tp-md border border-tp-line p-3">
          <dt className="text-xs text-tp-muted">{label}</dt>
          <dd className="tp-data text-sm text-tp-text">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

// Retiring is a review in three steps: what happened, what was learned, how the playbook changes.
// Nothing is deleted: the orders, the wallet and these notes all stay.
export function RetireFlow({
  trader,
  onClose,
}: {
  trader: Trader
  onClose: () => void
}): JSX.Element {
  const review = useRetirementReview(trader.trader_id)
  const retire = useRetireTrader()
  const [step, setStep] = useState<1 | 2 | 3>(1)
  const [lessons, setLessons] = useState('')
  const [playbook, setPlaybook] = useState(trader.playbook)

  return (
    <section
      aria-label={`Retire ${trader.name}`}
      className="flex flex-col gap-3 rounded-tp-md border border-tp-line-strong bg-tp-panel p-4"
    >
      <h3 className="font-semibold text-tp-text">
        Retire {trader.name} · step {step} of 3
      </h3>

      {step === 1 && (
        <>
          <p className="text-sm text-tp-text-2">Step 1: what this trader did.</p>
          {review.isPending && <Skeleton className="h-24" />}
          {review.isError && <p className="text-sm text-tp-danger">{message(review.error)}</p>}
          {review.data && (
            <>
              <HistoryList history={review.data.history} />
              {review.data.blocker && (
                <p role="alert" className="text-sm font-semibold text-tp-danger">
                  {review.data.blocker}
                </p>
              )}
              <div className="flex gap-2">
                <Button
                  variant="primary"
                  disabled={!review.data.can_retire}
                  onClick={() => setStep(2)}
                >
                  Next: lessons
                </Button>
                <Button onClick={onClose}>Cancel</Button>
              </div>
            </>
          )}
        </>
      )}

      {step === 2 && (
        <>
          <label htmlFor="retire-lessons" className="text-sm text-tp-text-2">
            Step 2: what did this trader learn? What worked, what did not?
          </label>
          <textarea
            id="retire-lessons"
            className={FIELD}
            rows={5}
            value={lessons}
            onChange={(e) => setLessons(e.target.value)}
          />
          <div className="flex gap-2">
            <Button variant="primary" disabled={!lessons.trim()} onClick={() => setStep(3)}>
              Next: playbook
            </Button>
            <Button onClick={() => setStep(1)}>Back</Button>
          </div>
        </>
      )}

      {step === 3 && (
        <>
          <label htmlFor="retire-playbook" className="text-sm text-tp-text-2">
            Step 3: update the playbook. This is what the next trader can start from.
          </label>
          <textarea
            id="retire-playbook"
            className={FIELD}
            rows={6}
            value={playbook}
            onChange={(e) => setPlaybook(e.target.value)}
          />
          {retire.isError && <p className="text-sm text-tp-danger">{message(retire.error)}</p>}
          <p className="text-sm text-tp-text-2">
            Retiring stops this wallet from trading. All of its history stays.
          </p>
          <div className="flex gap-2">
            <Button
              variant="primary"
              disabled={retire.isPending}
              onClick={() =>
                retire.mutate(
                  { traderId: trader.trader_id, lessons, playbook },
                  { onSuccess: onClose },
                )
              }
            >
              Retire {trader.name}
            </Button>
            <Button onClick={() => setStep(2)}>Back</Button>
          </div>
        </>
      )}
    </section>
  )
}
