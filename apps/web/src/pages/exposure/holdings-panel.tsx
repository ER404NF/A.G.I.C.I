import { useState, type ChangeEvent, type FormEvent, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Skeleton } from '../../components/ui/skeleton'
import {
  errorText,
  searchOwners,
  useAddHolding,
  useDecideMatch,
  useHoldings,
  useImportHoldings,
  useRemoveHolding,
  useSuggestions,
  useUndoMatch,
  type Holding,
  type OwnerName,
} from '../../services/exposure.service'
import { Panel, Problem } from './panel'
import { REASONS } from './wording'

const MAX_CSV_BYTES = 1_000_000

export function HoldingsPanel(): JSX.Element {
  const holdings = useHoldings()
  return (
    <Panel title="Your holdings">
      <p className="text-sm text-tp-text-2">
        Only the company name is needed. Holdings stay on this computer, and the AI assistant cannot
        see them. EPA lists owners by its own spelling, so you confirm which owner names are yours.
      </p>
      {holdings.isPending && <Skeleton className="h-16 w-full" />}
      {holdings.isError && <Problem text={errorText(holdings.error)} />}
      {holdings.data?.length === 0 && (
        <p className="text-sm text-tp-text">No holdings yet. Add one or import a file.</p>
      )}
      {holdings.data && holdings.data.length > 0 && (
        <ul className="flex flex-col divide-y divide-tp-line">
          {holdings.data.map((holding) => (
            <HoldingRow key={holding.holding_id} holding={holding} />
          ))}
        </ul>
      )}
      <div className="grid gap-4 border-t border-tp-line pt-3 sm:grid-cols-2">
        <AddHolding />
        <ImportHoldings />
      </div>
    </Panel>
  )
}

function AddHolding(): JSX.Element {
  const add = useAddHolding()
  const [name, setName] = useState('')
  const [ticker, setTicker] = useState('')
  const [weight, setWeight] = useState('')

  function submit(event: FormEvent): void {
    event.preventDefault()
    add.mutate(
      { name, ticker: ticker.trim() || null, weight: weight.trim() || null },
      {
        onSuccess: () => {
          setName('')
          setTicker('')
          setWeight('')
        },
      },
    )
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2">
      <h3 className="font-semibold text-tp-text">Add one</h3>
      <Field id="holding-name" label="Company name">
        <Input
          id="holding-name"
          autoComplete="off"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <div className="grid grid-cols-2 gap-2">
        <Field id="holding-ticker" label="Ticker (optional)">
          <Input
            id="holding-ticker"
            autoComplete="off"
            value={ticker}
            onChange={(event) => setTicker(event.target.value)}
          />
        </Field>
        <Field id="holding-weight" label="Weight % (optional)">
          <Input
            id="holding-weight"
            inputMode="decimal"
            autoComplete="off"
            value={weight}
            onChange={(event) => setWeight(event.target.value)}
          />
        </Field>
      </div>
      <Problem text={add.error ? errorText(add.error) : null} />
      <div>
        <Button type="submit" disabled={name.trim() === '' || add.isPending}>
          Add holding
        </Button>
      </div>
    </form>
  )
}

// Checked first; nothing is added until the person has seen what would be.
function ImportHoldings(): JSX.Element {
  const run = useImportHoldings()
  const [content, setContent] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const result = run.data
  const bad = result?.lines.filter((line) => line.problem !== null) ?? []

  async function choose(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    run.reset()
    setContent(null)
    setProblem(null)
    const file = event.target.files?.[0]
    if (!file) return
    if (file.size > MAX_CSV_BYTES) {
      setProblem('That file is larger than 1 MB.')
      return
    }
    const text = await file.text()
    setContent(text)
    run.mutate({ content: text, apply: false })
  }

  return (
    <div className="flex flex-col gap-2">
      <h3 className="font-semibold text-tp-text">Import a file</h3>
      <label htmlFor="holdings-file" className="text-sm font-semibold text-tp-text">
        CSV file with company names
      </label>
      <input
        id="holdings-file"
        type="file"
        accept=".csv,text/csv"
        onChange={(event) => void choose(event)}
        className="text-sm text-tp-text-2"
      />
      <p className="text-xs text-tp-muted">
        Columns: name, and if you like ticker and weight. The file is read here and not uploaded
        anywhere.
      </p>
      <Problem text={problem ?? (run.error ? errorText(run.error) : null)} />
      {result && (
        <div role="status" className="flex flex-col gap-2 text-sm text-tp-text">
          <p>
            {result.applied
              ? `Added ${result.good} ${result.good === 1 ? 'holding' : 'holdings'}.`
              : `${result.good} of ${result.lines.length} lines can be added. Nothing has been added yet.`}
          </p>
          {bad.length > 0 && (
            <ul className="ml-5 list-disc text-tp-text-2">
              {bad.map((line) => (
                <li key={line.line}>
                  Line {line.line}
                  {line.name ? ` (${line.name})` : ''}: {line.problem}
                </li>
              ))}
            </ul>
          )}
          {!result.applied && result.good > 0 && (
            <div>
              <Button
                variant="primary"
                disabled={run.isPending || content === null}
                onClick={() => content !== null && run.mutate({ content, apply: true })}
              >
                Add {result.good} {result.good === 1 ? 'holding' : 'holdings'}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function dates(from: string | null, to: string | null): string {
  if (from && to) return `, valid ${from} to ${to}`
  if (from) return `, valid from ${from}`
  return to ? `, valid until ${to}` : ', no start or end date'
}

function HoldingRow({ holding }: { holding: Holding }): JSX.Element {
  const [open, setOpen] = useState(false)
  const remove = useRemoveHolding()
  const undo = useUndoMatch()
  const failed = remove.error ?? undo.error
  const linked = holding.matches.filter((match) => match.is_match).length
  return (
    <li className="flex flex-col gap-2 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="tp-wrap font-semibold text-tp-text">
            {holding.name}
            {holding.ticker && (
              <span className="font-normal text-tp-text-2"> · {holding.ticker}</span>
            )}
            {holding.weight && (
              <span className="font-normal text-tp-text-2"> · {holding.weight}%</span>
            )}
          </h3>
          <p className="text-sm text-tp-text-2">
            {linked === 0
              ? 'No owner name confirmed, so it cannot show up yet.'
              : `${linked} owner ${linked === 1 ? 'name' : 'names'} confirmed.`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            aria-expanded={open}
            aria-label={`Find owner names for ${holding.name}`}
            onClick={() => setOpen(!open)}
          >
            {open ? 'Close' : 'Find owner names'}
          </Button>
          <Button
            variant="ghost"
            aria-label={`Remove ${holding.name}`}
            disabled={remove.isPending}
            onClick={() => remove.mutate(holding.holding_id)}
          >
            Remove
          </Button>
        </div>
      </div>
      <Problem text={failed ? errorText(failed) : null} />
      {holding.matches.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm">
          {holding.matches.map((match) => (
            <li key={match.match_id} className="flex flex-wrap items-center gap-2 text-tp-text">
              <span className="tp-wrap">
                {match.is_match ? 'Is' : 'Is not'} <strong>{match.owner_name}</strong>
                <span className="text-tp-text-2">
                  {' '}
                  ({match.basis}
                  {match.is_match ? dates(match.valid_from, match.valid_to) : ''})
                </span>
              </span>
              <Button
                variant="ghost"
                aria-label={`Undo ${match.owner_name}`}
                disabled={undo.isPending}
                onClick={() => undo.mutate(match.match_id)}
              >
                Undo
              </Button>
            </li>
          ))}
        </ul>
      )}
      {open && <OwnerFinder holding={holding} />}
    </li>
  )
}

function OwnerFinder({ holding }: { holding: Holding }): JSX.Element {
  const suggestions = useSuggestions(holding.holding_id, true)
  const [text, setText] = useState('')
  const [found, setFound] = useState<OwnerName[] | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const known = new Set(holding.matches.map((match) => match.owner_name))
  const owners = (found ?? suggestions.data ?? []).filter((owner) => !known.has(owner.name))
  const id = `owner-search-${holding.holding_id}`

  async function search(event: FormEvent): Promise<void> {
    event.preventDefault()
    setProblem(null)
    try {
      setFound(await searchOwners(text))
    } catch (error) {
      setProblem(errorText(error))
    }
  }

  return (
    <div className="flex flex-col gap-3 rounded-tp-md border border-tp-line bg-tp-surface p-3">
      <form onSubmit={(event) => void search(event)} className="flex flex-wrap items-end gap-2">
        <Field id={id} label="Search EPA’s owner names">
          <Input
            id={id}
            autoComplete="off"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        </Field>
        <Button type="submit" disabled={text.trim() === ''}>
          Search
        </Button>
        {found && <Button onClick={() => setFound(null)}>Back to suggestions</Button>}
      </form>
      <Problem text={problem ?? (suggestions.error ? errorText(suggestions.error) : null)} />
      <p className="text-sm text-tp-text-2">
        {found
          ? 'Search results.'
          : 'Suggestions by spelling only. None is linked until you confirm it.'}{' '}
        A company may own sites under other names, such as a subsidiary or a former name.
      </p>
      {suggestions.isPending && <Skeleton className="h-10 w-full" />}
      {!suggestions.isPending && owners.length === 0 && (
        <p className="text-sm text-tp-text">
          {found ? 'No owner name contains that.' : 'No similar owner name. Try a search.'}
        </p>
      )}
      <ul className="flex flex-col divide-y divide-tp-line">
        {owners.map((owner) => (
          <li key={owner.name} className="flex flex-col gap-2 py-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="tp-wrap text-sm text-tp-text">
                <strong>{owner.name}</strong>
                <span className="text-tp-text-2">
                  {' '}
                  · {owner.sites} {owner.sites === 1 ? 'site' : 'sites'} · latest year{' '}
                  {owner.newest_year}
                  {owner.reason ? ` · ${REASONS[owner.reason] ?? owner.reason}` : ''}
                </span>
              </span>
              {chosen !== owner.name && (
                <Button
                  aria-label={`Decide about ${owner.name}`}
                  onClick={() => setChosen(owner.name)}
                >
                  Decide
                </Button>
              )}
            </div>
            {chosen === owner.name && (
              <Decision holding={holding} owner={owner.name} close={() => setChosen(null)} />
            )}
          </li>
        ))}
      </ul>
    </div>
  )
}

function Decision({
  holding,
  owner,
  close,
}: {
  holding: Holding
  owner: string
  close: () => void
}): JSX.Element {
  const decide = useDecideMatch()
  const [basis, setBasis] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const id = `decision-${holding.holding_id}`

  function send(isMatch: boolean): void {
    decide.mutate(
      {
        holding_id: holding.holding_id,
        owner_name: owner,
        is_match: isMatch,
        basis: basis.trim(),
        valid_from: from || null,
        valid_to: to || null,
      },
      { onSuccess: close },
    )
  }

  return (
    <div className="flex flex-col gap-2 rounded-tp-md border border-tp-line bg-tp-panel p-3">
      <Field
        id={`${id}-basis`}
        label="How do you know?"
        hint="For example: annual report 2023, list of subsidiaries."
      >
        <Input
          id={`${id}-basis`}
          aria-describedby={`${id}-basis-hint`}
          autoComplete="off"
          value={basis}
          onChange={(event) => setBasis(event.target.value)}
        />
      </Field>
      <div className="grid grid-cols-2 gap-2">
        <Field id={`${id}-from`} label="Owned from (optional)">
          <Input
            id={`${id}-from`}
            type="date"
            value={from}
            onChange={(event) => setFrom(event.target.value)}
          />
        </Field>
        <Field id={`${id}-to`} label="Owned until (optional)">
          <Input
            id={`${id}-to`}
            type="date"
            value={to}
            onChange={(event) => setTo(event.target.value)}
          />
        </Field>
      </div>
      <Problem text={decide.error ? errorText(decide.error) : null} />
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          disabled={basis.trim() === '' || decide.isPending}
          onClick={() => send(true)}
        >
          Yes, this is {holding.name}
        </Button>
        <Button disabled={basis.trim() === '' || decide.isPending} onClick={() => send(false)}>
          No, another company
        </Button>
        <Button variant="ghost" onClick={close}>
          Cancel
        </Button>
      </div>
    </div>
  )
}
