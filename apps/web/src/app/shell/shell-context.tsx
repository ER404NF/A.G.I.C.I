import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  type Dispatch,
  type JSX,
  type ReactNode,
} from 'react'
import { useSidebarMode } from '../../hooks/use-sidebar-mode'
import { loadPreferences, updatePreferences } from '../../lib/ui-preferences'
import type { ShellAction } from './shell-actions'
import { initialShellState, shellReducer } from './shell-reducer'
import type { ShellUiState } from './shell.types'

interface ShellContextValue {
  state: ShellUiState
  dispatch: Dispatch<ShellAction>
}

const ShellContext = createContext<ShellContextValue | null>(null)

// M2.50: the shell provider sits between the QueryClientProvider and the
// router, so sidebar/AI state survives every navigation inside /app.
export function ShellProvider({ children }: { children: ReactNode }): JSX.Element {
  const mode = useSidebarMode()
  const [initialDesktopOpen] = useState(() => loadPreferences().desktopSidebarOpen)
  // The latest desktop preference; read only inside effects (never in render).
  const desktopOpen = useRef(initialDesktopOpen)
  const [state, dispatch] = useReducer(shellReducer, undefined, () =>
    initialShellState(mode, initialDesktopOpen),
  )

  // Follow the responsive mode (M2.49): the reducer restores the desktop
  // preference when returning to docked and closes a drawer otherwise.
  useEffect(() => {
    dispatch({
      type: 'sidebar/set-mode',
      mode,
      desktopOpen: desktopOpen.current,
    })
  }, [mode])

  // Persist ONLY the desktop (docked) open state (M2.79). A drawer's open
  // state is never stored: it always starts closed after a reload.
  useEffect(() => {
    if (state.sidebar.mode === 'docked') {
      desktopOpen.current = state.sidebar.open
      updatePreferences({ desktopSidebarOpen: state.sidebar.open })
    }
  }, [state.sidebar.mode, state.sidebar.open])

  const value = useMemo(() => ({ state, dispatch }), [state])
  return <ShellContext.Provider value={value}>{children}</ShellContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useShell(): ShellContextValue {
  const context = useContext(ShellContext)
  if (context === null) {
    throw new Error('useShell must be used within ShellProvider')
  }
  return context
}
