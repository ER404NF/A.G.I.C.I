import { useQueryClient } from '@tanstack/react-query'
import { LogOut, Settings, Database, User } from 'lucide-react'
import type { JSX } from 'react'
import { DropdownMenu } from 'radix-ui'
import { Link, useNavigate } from 'react-router'
import { useShell } from '../../../app/shell/shell-context'
import { useSidebarMode } from '../../../hooks/use-sidebar-mode'
import { useSession } from '../../../hooks/use-session'
import { loadPreferences } from '../../../lib/ui-preferences'
import { Z } from '../../../lib/z-index'
import { clearPrivateData } from '../../../router/auth-loader'
import { ROUTES } from '../../../router/routes'
import { logout, setSessionState } from '../../../services/session.service'

const ITEM =
  'tp-target flex cursor-default select-none items-center gap-2 rounded-tp-sm px-3 text-sm text-tp-text outline-none data-[highlighted]:bg-tp-surface'

// M2.35: Radix DropdownMenu. Account label, Settings, Data sources, Sign out.
// No broker balance/order controls here.
export function ProfileMenu(): JSX.Element {
  const session = useSession()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { dispatch } = useShell()
  const mode = useSidebarMode()
  const email = session.status === 'authenticated' ? session.user.email : 'Account'

  async function signOut(): Promise<void> {
    // 1. call the M1 logout endpoint; 2. drop private query data; 3. clear the
    // shell's ephemeral state; 4. go to /login; 5. `replace` so Back cannot
    // restore an interactive stale protected view (the protected loader also
    // fails closed on any re-entry).
    await logout()
    setSessionState(queryClient, { status: 'unauthenticated' })
    clearPrivateData(queryClient)
    dispatch({
      type: 'shell/reset',
      mode,
      desktopOpen: loadPreferences().desktopSidebarOpen,
    })
    void navigate(ROUTES.login, { replace: true })
  }

  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger
        aria-label="Open profile menu"
        className="tp-target inline-flex shrink-0 items-center justify-center rounded-full border border-tp-line-strong bg-tp-surface text-tp-text hover:bg-tp-elevated"
      >
        <User aria-hidden="true" className="h-5 w-5" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={8}
          style={{ zIndex: Z.popover }}
          className="min-w-56 rounded-tp-md border border-tp-line bg-tp-elevated p-1 shadow-xl"
        >
          <DropdownMenu.Label className="tp-wrap px-3 py-2 text-xs text-tp-muted">
            {email}
          </DropdownMenu.Label>
          <DropdownMenu.Item asChild>
            <Link to={ROUTES.settings} className={ITEM}>
              <Settings aria-hidden="true" className="h-4 w-4" />
              Settings
            </Link>
          </DropdownMenu.Item>
          <DropdownMenu.Item asChild>
            <Link to={ROUTES.settingsDataSources} className={ITEM}>
              <Database aria-hidden="true" className="h-4 w-4" />
              Data sources
            </Link>
          </DropdownMenu.Item>
          <DropdownMenu.Separator className="my-1 h-px bg-tp-line" />
          <DropdownMenu.Item className={ITEM} onSelect={() => void signOut()}>
            <LogOut aria-hidden="true" className="h-4 w-4" />
            Sign out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
