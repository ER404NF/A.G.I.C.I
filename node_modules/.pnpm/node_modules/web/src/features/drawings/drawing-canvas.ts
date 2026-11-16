// M7.91-M7.99: paint projected drawings onto a 2D canvas context. It only turns `Shape`s into canvas
// calls; every decision (where a shape is, what colour, what it says) was already made by the pure
// projector. The context is a structural subset of `CanvasRenderingContext2D`, so tests drive it
// with a recording fake and the chart passes in the real one from the library's canvas target.
import type { Point, Rect } from './drawing.types'
import { VISIBLE_HANDLE_DIAMETER_PX } from './drawing-geometry'
import type {
  DrawingPalette,
  ProjectedDrawing,
  Shape,
  StrokeStyle,
  TextShape,
} from './drawing-projection'

export type PaintContext = Pick<
  CanvasRenderingContext2D,
  | 'save'
  | 'restore'
  | 'beginPath'
  | 'closePath'
  | 'moveTo'
  | 'lineTo'
  | 'rect'
  | 'clip'
  | 'stroke'
  | 'fill'
  | 'fillRect'
  | 'strokeRect'
  | 'fillText'
  | 'measureText'
  | 'setLineDash'
  | 'arc'
  | 'lineWidth'
  | 'lineCap'
  | 'lineJoin'
  | 'strokeStyle'
  | 'fillStyle'
  | 'font'
  | 'textAlign'
  | 'textBaseline'
>

const FONT_FAMILY = 'system-ui, -apple-system, "Segoe UI", sans-serif'
const LABEL_PADDING_X = 4
const LABEL_PADDING_Y = 2

export function fontOf(shape: Pick<TextShape, 'fontSize' | 'bold' | 'italic'>): string {
  return `${shape.italic ? 'italic ' : ''}${shape.bold ? 'bold ' : ''}${shape.fontSize}px ${FONT_FAMILY}`
}

function applyStroke(ctx: PaintContext, stroke: StrokeStyle): void {
  ctx.strokeStyle = stroke.color
  ctx.lineWidth = stroke.width
  ctx.setLineDash(stroke.dash)
}

function paintShape(ctx: PaintContext, shape: Shape): void {
  switch (shape.kind) {
    case 'line':
      applyStroke(ctx, shape.stroke)
      ctx.beginPath()
      ctx.moveTo(shape.a.x, shape.a.y)
      ctx.lineTo(shape.b.x, shape.b.y)
      ctx.stroke()
      return
    case 'rect': {
      const { left, top, right, bottom } = shape.rect
      if (shape.fill !== null) {
        ctx.fillStyle = shape.fill
        ctx.fillRect(left, top, right - left, bottom - top)
      }
      if (shape.stroke !== null) {
        applyStroke(ctx, shape.stroke)
        ctx.strokeRect(left, top, right - left, bottom - top)
      }
      return
    }
    case 'arrowhead':
      ctx.strokeStyle = shape.color
      ctx.lineWidth = shape.width
      ctx.setLineDash([])
      ctx.beginPath()
      ctx.moveTo(shape.wings[0].x, shape.wings[0].y)
      ctx.lineTo(shape.tip.x, shape.tip.y)
      ctx.lineTo(shape.wings[1].x, shape.wings[1].y)
      ctx.stroke()
      return
    case 'text':
      paintText(ctx, shape)
  }
}

function paintText(ctx: PaintContext, shape: TextShape): void {
  ctx.font = fontOf(shape)
  ctx.textBaseline = 'middle'
  ctx.textAlign = shape.align
  const lines = shape.text.split('\n')
  const lineHeight = shape.fontSize * 1.25
  const top = shape.at.y - ((lines.length - 1) * lineHeight) / 2
  lines.forEach((text, index) => {
    const y = top + index * lineHeight
    if (shape.background !== null && text !== '') {
      const width = ctx.measureText(text).width
      const left =
        shape.align === 'left'
          ? shape.at.x
          : shape.align === 'center'
            ? shape.at.x - width / 2
            : shape.at.x - width
      ctx.fillStyle = shape.background
      ctx.fillRect(
        left - LABEL_PADDING_X,
        y - shape.fontSize / 2 - LABEL_PADDING_Y,
        width + LABEL_PADDING_X * 2,
        shape.fontSize + LABEL_PADDING_Y * 2,
      )
    }
    ctx.fillStyle = shape.color
    ctx.fillText(text, shape.at.x, y)
  })
}

function paintHandle(ctx: PaintContext, at: Point, palette: DrawingPalette): void {
  ctx.setLineDash([])
  ctx.lineWidth = 2
  ctx.strokeStyle = palette.line
  ctx.fillStyle = palette.textBackground
  ctx.beginPath()
  ctx.arc(at.x, at.y, VISIBLE_HANDLE_DIAMETER_PX / 2, 0, Math.PI * 2)
  ctx.fill()
  ctx.stroke()
}

export interface FrameToPaint {
  pane: Rect
  drawings: readonly ProjectedDrawing[] // already in paint order (lowest z first)
  selectedId: string | null
  draft: ProjectedDrawing | null // the shape being placed, painted last
  palette: DrawingPalette
}

// Everything is clipped to the pane, so a long line never spills over the price or time axis.
export function paintFrame(ctx: PaintContext, frame: FrameToPaint): void {
  const { pane } = frame
  ctx.save()
  ctx.beginPath()
  ctx.rect(pane.left, pane.top, pane.right - pane.left, pane.bottom - pane.top)
  ctx.clip()
  ctx.lineCap = 'round'
  ctx.lineJoin = 'round'
  for (const drawing of frame.drawings) {
    for (const shape of drawing.shapes) paintShape(ctx, shape)
  }
  if (frame.draft !== null) {
    for (const shape of frame.draft.shapes) paintShape(ctx, shape)
    for (const handle of frame.draft.handles) paintHandle(ctx, handle, frame.palette)
  }
  const selected = frame.drawings.find((drawing) => drawing.id === frame.selectedId)
  if (selected !== undefined) {
    for (const handle of selected.handles) paintHandle(ctx, handle, frame.palette)
  }
  ctx.restore()
}

// Measures text the way it will be painted (same font string), on an offscreen canvas. Without a
// canvas (a test DOM, a server) it falls back to a width estimate, so layout still works.
export type TextMeasure = (
  text: string,
  fontSize: number,
  bold: boolean,
  italic: boolean,
) => { width: number; height: number }

export function createTextMeasurer(): TextMeasure {
  let context: CanvasRenderingContext2D | null | undefined
  return (text, fontSize, bold, italic) => {
    const lines = text.split('\n')
    const height = lines.length * fontSize * 1.25
    if (context === undefined) {
      try {
        context =
          typeof document === 'undefined' ? null : document.createElement('canvas').getContext('2d')
      } catch {
        context = null
      }
    }
    if (context === null || context === undefined) {
      const longest = Math.max(...lines.map((line) => line.length))
      return { width: longest * fontSize * 0.6, height }
    }
    context.font = fontOf({ fontSize, bold, italic })
    return { width: Math.max(...lines.map((line) => context!.measureText(line).width)), height }
  }
}
