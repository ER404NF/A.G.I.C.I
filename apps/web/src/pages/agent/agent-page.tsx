import type { JSX } from 'react'
import { Link } from 'react-router'
import { Button } from '../../components/ui/button'
import { ErrorState } from '../../components/ui/error-state'
import { Skeleton } from '../../components/ui/skeleton'
import { usePageTitle } from '../../hooks/use-page-title'
import { ROUTES } from '../../router/routes'
import { useAgentStatus } from '../../services/agent.service'

function Meter({
  label,
  limit,
  inUse,
  note,
  used = 'in use',
}: {
  label: string
  limit: number
  inUse: number
  note?: string
  used?: string
}): JSX.Element {
  return (
    <div className="rounded-tp-md border border-tp-line p-4">
      <p className="text-sm font-semibold text-tp-text">{label}</p>
      <p className="tp-data text-2xl text-tp-text">
        {inUse}{' '}
        <span className="text-base text-tp-muted">
          of {limit} {used}
        </span>
      </p>
      <progress aria-label={`${label} ${used}`} max={limit} value={inUse} className="w-full" />
      {note && <p className="mt-1 text-xs text-tp-muted">{note}</p>}
    </div>
  )
}

export function AgentPage(): JSX.Element {
  usePageTitle('Agent')
  const status = useAgentStatus()
  return (
    <div className="mx-auto flex max-w-[960px] flex-col gap-4 p-6">
      <h1 className="text-2xl font-semibold text-tp-text">Agent</h1>
      <p className="text-sm text-tp-text-2">
        What the research assistant may use on this computer, and what it is using now. It works
        through NVIDIA with your own key. See the computer check on the{' '}
        <Link to={ROUTES.settingsSetup} className="text-tp-accent underline">
          Setup check
        </Link>{' '}
        page.
      </p>
      {status.isPending && <Skeleton className="h-32" />}
      {status.isError && (
        <ErrorState
          title="Agent status is unavailable"
          action={<Button onClick={() => void status.refetch()}>Try again</Button>}
        />
      )}
      {status.data && (
        <>
          <p className="text-xs text-tp-muted">
            Limits are starting estimates based on this computer's {status.data.basis}.
          </p>
          <div className="grid gap-3 sm:grid-cols-3">
            <Meter
              label="Chats"
              limit={status.data.chats.limit}
              inUse={status.data.chats.in_use}
              note="Questions to the research assistant."
            />
            {status.data.browsers.connected ? (
              <Meter
                label="Browsers"
                limit={status.data.browsers.limit}
                inUse={status.data.browsers.in_use}
                note={`Engine: ${status.data.browsers.engine ?? 'connected'}`}
              />
            ) : (
              <div className="rounded-tp-md border border-tp-line p-4">
                <p className="text-sm font-semibold text-tp-text">Browsers</p>
                <p className="text-tp-text-2">Not in this version</p>
                <p className="mt-1 text-xs text-tp-muted">The agent cannot open a browser.</p>
              </div>
            )}
            <Meter
              label="AI traders"
              limit={status.data.traders.limit}
              inUse={status.data.traders.in_use}
              used="prepared"
              note="They do not trade in this version."
            />
          </div>
        </>
      )}
    </div>
  )
}
