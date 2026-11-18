import type { JSX, ReactNode } from 'react'

// M2.14 / M2.15 / M2.40: one primary scroll owner — the <main> region. The
// shell is exactly the viewport height, the header is sticky, and the docked
// sidebar (when present) scrolls its own list. `.tp-workspace` makes the main
// region a container-query context, since its width changes when the docked
// sidebar or the docked AI panel opens (M2.39, M10.48).
export function WorkspaceFrame({
  children,
  sidebar,
  aiPanel = null,
}: {
  children: ReactNode
  sidebar: ReactNode
  aiPanel?: ReactNode
}): JSX.Element {
  return (
    <div className="flex min-h-0 flex-1">
      <main id="main-content" tabIndex={-1} className="tp-workspace min-w-0 flex-1 overflow-y-auto">
        {children}
      </main>
      {aiPanel}
      {sidebar}
    </div>
  )
}
