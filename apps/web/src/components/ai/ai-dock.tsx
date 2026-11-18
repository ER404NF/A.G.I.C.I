import { X } from 'lucide-react'
import { type JSX, type KeyboardEvent, useEffect, useRef, useState } from 'react'
import { useShell } from '../../app/shell/shell-context'
import { loadPreferences, updatePreferences } from '../../lib/ui-preferences'
import { Z } from '../../lib/z-index'
import { AiPanelBody, DockedPanel } from './ai-panel-body'
import { AiResizeHandle } from './ai-resize-handle'

// M10.48: on desktop the assistant's panel is docked at the right of the page, beside the chart and
// not over it (a plain <aside>, like the watchlists: no focus trap, the page stays usable). It is
// resizable and remembers its width. Opening moves focus to its title; Escape or Close returns focus
// to whichever launcher exists. On compact screens `AiPanel` shows the same body as a modal sheet.

export const AI_PANEL_ID = 'ai-panel'
// The panel's width, published for the floating launcher so that it sits beside the panel instead of
// over it (and over the composer's Send button).
export const AI_PANEL_WIDTH_VAR = '--ai-panel-width'

export function AiDock(): JSX.Element {
  const { dispatch } = useShell()
  const [width, setWidth] = useState(() => loadPreferences().aiPanelWidth)
  const title = useRef<HTMLHeadingElement | null>(null)

  // a docked panel has no focus trap, so opening it has to bring focus in by hand
  useEffect(() => {
    title.current?.focus()
  }, [])

  useEffect(() => {
    const root = document.documentElement
    root.style.setProperty(AI_PANEL_WIDTH_VAR, `${width}px`)
    return () => {
      root.style.removeProperty(AI_PANEL_WIDTH_VAR)
    }
  }, [width])

  const close = () => {
    dispatch({ type: 'ai/close' })
    // after React has taken the panel away: the launcher may have moved while it was open
    queueMicrotask(() => document.querySelector<HTMLElement>('[data-ai-launcher]')?.focus())
  }
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === 'Escape' && !event.defaultPrevented) {
      event.stopPropagation()
      close()
    }
  }

  return (
    <aside
      id={AI_PANEL_ID}
      aria-label="AI Research"
      onKeyDown={onKeyDown}
      style={{ width, maxWidth: '50vw', zIndex: Z.dockedPanel }}
      className="relative flex min-h-0 shrink-0 flex-col border-l border-tp-line bg-tp-elevated p-4"
    >
      <AiResizeHandle
        width={width}
        onResize={setWidth}
        onCommit={(next) => updatePreferences({ aiPanelWidth: next })}
      />
      <div className="flex items-start justify-between gap-4">
        <h2
          ref={title}
          tabIndex={-1}
          className="text-xl font-semibold text-tp-text outline-none focus-visible:underline"
        >
          AI Research
        </h2>
        <button
          type="button"
          aria-label="Close"
          onClick={close}
          className="tp-target inline-flex items-center justify-center rounded-tp-md text-tp-text-2 hover:bg-tp-surface"
        >
          <X aria-hidden="true" className="h-5 w-5" />
        </button>
      </div>
      <DockedPanel>
        <AiPanelBody />
      </DockedPanel>
    </aside>
  )
}
