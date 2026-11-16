import { Search, X } from 'lucide-react'
import { useCallback, useRef, type JSX } from 'react'
import { Dialog } from 'radix-ui'
import { useShell } from '../../../app/shell/shell-context'
import { useSearchShortcut } from '../../../hooks/use-keyboard-shortcuts'
import { useFullSearch } from '../../../hooks/use-sidebar-mode'
import { Z } from '../../../lib/z-index'
import { SearchField } from './search-field'

// M2.16 / M2.38 / M2.75: >= 900px shows the full search input in the header;
// below that a compact trigger opens an expanded search surface (never a
// squeezed unusable input): input focused, Escape closes and returns focus.
export function HeaderSearch(): JSX.Element {
  const full = useFullSearch()
  const { state, dispatch } = useShell()
  const inputRef = useRef<HTMLInputElement>(null)

  // Ctrl/Cmd+K: focus the input when it is visible, else open the compact surface.
  const onShortcut = useCallback(() => {
    if (full) inputRef.current?.focus()
    else dispatch({ type: 'compact-search/open' })
  }, [full, dispatch])
  useSearchShortcut(onShortcut)

  if (full) {
    return (
      <div className="min-w-0 flex-1">
        <SearchField id="global-search" inputRef={inputRef} label="Global search" />
      </div>
    )
  }

  return (
    <div className="flex min-w-0 flex-1 justify-end">
      <Dialog.Root
        open={state.compactSearchOpen}
        onOpenChange={(open) =>
          dispatch({
            type: open ? 'compact-search/open' : 'compact-search/close',
          })
        }
      >
        <Dialog.Trigger
          aria-label="Search"
          aria-keyshortcuts="Control+K Meta+K"
          className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
        >
          <Search aria-hidden="true" className="h-5 w-5" />
        </Dialog.Trigger>
        <Dialog.Portal>
          <Dialog.Overlay style={{ zIndex: Z.modalScrim }} className="fixed inset-0 bg-tp-scrim" />
          <Dialog.Content
            style={{ zIndex: Z.modal }}
            aria-describedby={undefined}
            className="fixed left-0 right-0 top-0 border-b border-tp-line bg-tp-panel p-3 shadow-2xl"
          >
            <Dialog.Title className="sr-only">Search markets</Dialog.Title>
            <div className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <SearchField
                  id="compact-search"
                  autoFocus
                  onNavigate={() => dispatch({ type: 'compact-search/close' })}
                />
              </div>
              <Dialog.Close
                aria-label="Close search"
                className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
              >
                <X aria-hidden="true" className="h-5 w-5" />
              </Dialog.Close>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </div>
  )
}
