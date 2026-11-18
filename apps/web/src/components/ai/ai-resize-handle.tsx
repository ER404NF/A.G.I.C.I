import { type JSX, type KeyboardEvent, type PointerEvent, useRef } from 'react'
import { AI_PANEL_WIDTH, clampAiPanelWidth } from '../../lib/ui-preferences'

// The drag handle on the docked AI panel's left edge (M10.48: resizable). A separator you can move
// with the pointer or the keyboard: dragging left makes the panel wider, so Left widens and Right
// narrows; Shift takes a bigger step; Home and End go to the narrowest and the widest.

const STEP = 16
const BIG_STEP = 64

interface ResizeHandleProps {
  width: number
  onResize: (width: number) => void
  /** Called when a drag or a key press has settled on a width, to keep it. */
  onCommit: (width: number) => void
}

export function AiResizeHandle({ width, onResize, onCommit }: ResizeHandleProps): JSX.Element {
  const drag = useRef<{ startX: number; startWidth: number } | null>(null)

  const onPointerDown = (event: PointerEvent<HTMLDivElement>) => {
    drag.current = { startX: event.clientX, startWidth: width }
    event.currentTarget.setPointerCapture?.(event.pointerId)
    event.preventDefault()
  }
  const onPointerMove = (event: PointerEvent<HTMLDivElement>) => {
    const start = drag.current
    if (start === null) return
    onResize(clampAiPanelWidth(start.startWidth + (start.startX - event.clientX)))
  }
  const finish = (event: PointerEvent<HTMLDivElement>) => {
    const start = drag.current
    if (start === null) return
    drag.current = null
    onCommit(clampAiPanelWidth(start.startWidth + (start.startX - event.clientX)))
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? BIG_STEP : STEP
    let next: number
    if (event.key === 'ArrowLeft') next = width + step
    else if (event.key === 'ArrowRight') next = width - step
    else if (event.key === 'Home') next = AI_PANEL_WIDTH.min
    else if (event.key === 'End') next = AI_PANEL_WIDTH.max
    else return
    event.preventDefault()
    const settled = clampAiPanelWidth(next)
    onResize(settled)
    onCommit(settled)
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the AI panel"
      aria-valuemin={AI_PANEL_WIDTH.min}
      aria-valuemax={AI_PANEL_WIDTH.max}
      aria-valuenow={width}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={finish}
      onPointerCancel={finish}
      onKeyDown={onKeyDown}
      className="absolute inset-y-0 left-0 z-10 w-2 -translate-x-1/2 cursor-col-resize touch-none bg-transparent hover:bg-tp-accent focus-visible:bg-tp-accent"
    />
  )
}
