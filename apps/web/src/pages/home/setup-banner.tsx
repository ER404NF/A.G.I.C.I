import type { JSX } from 'react'
import { Link } from 'react-router'
import { ROUTES } from '../../router/routes'
import { useSetupCheck, useSetupKeys } from '../../services/setup.service'

// First-run prompt. It sits BELOW the page so that arriving late moves nothing (M2.56), and it
// stays quiet when everything is set or when the check cannot run.
export function SetupBanner(): JSX.Element | null {
  const setup = useSetupCheck()
  const keys = useSetupKeys()
  const count = setup.data?.needs_action ?? 0
  // in the installed app every key is optional, so nothing is left to do
  if (keys.data?.desktop || count === 0) return null
  return (
    <p className="mx-auto w-full max-w-[720px] px-4 pb-6 text-center text-sm text-tp-text-2">
      {count} {count === 1 ? 'step' : 'steps'} left to unlock your markets.{' '}
      <Link className="font-semibold text-tp-accent underline" to={ROUTES.settingsSetup}>
        Open the setup check
      </Link>
    </p>
  )
}
