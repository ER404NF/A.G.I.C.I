import { useQueryClient } from '@tanstack/react-query'
import { useState, type JSX } from 'react'
import { queryKeys } from '../../api/query-keys'
import { Button } from '../../components/ui/button'
import { Spinner } from '../../components/ui/spinner'
import { restartApp, useRestartNeeded, type RestartOutcome } from '../../services/setup.service'

const PROBLEM: Record<Exclude<RestartOutcome, 'back'>, string> = {
  refused: 'The app could not restart itself. Close it and open it again.',
  timeout: 'The app has not come back yet. Close this window and open the app again.',
}

/** Shown after a key was saved or removed: the change is used once the app has restarted. */
export function RestartNotice(): JSX.Element | null {
  const client = useQueryClient()
  const needed = useRestartNeeded()
  const [state, setState] = useState<'idle' | 'restarting' | RestartOutcome>('idle')

  async function restart(): Promise<void> {
    setState('restarting')
    const outcome = await restartApp()
    if (outcome === 'back') {
      client.setQueryData(queryKeys.restartNeeded, false)
      void client.invalidateQueries()
    }
    setState(outcome)
  }

  if (!needed && state !== 'back') return null
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-3 rounded-tp-lg border border-tp-line-strong bg-tp-panel p-4 text-sm text-tp-text"
    >
      {!needed && state === 'back' ? (
        <p>The app has restarted. Your changes are in use.</p>
      ) : state === 'restarting' ? (
        <p className="flex items-center gap-2">
          <Spinner /> Restarting. This takes a few seconds; please leave this page open.
        </p>
      ) : (
        <>
          <p className="min-w-0 flex-1">
            {state === 'refused' || state === 'timeout'
              ? PROBLEM[state]
              : 'Your change is saved. It is used after the app restarts.'}
          </p>
          <Button variant="primary" onClick={() => void restart()}>
            Restart now
          </Button>
        </>
      )}
    </div>
  )
}
