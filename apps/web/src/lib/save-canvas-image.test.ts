import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  CHART_EXPORT_ATTRIBUTION,
  imageFileName,
  saveCanvasImage,
  stampChartAttribution,
} from './save-canvas-image'

describe('imageFileName (05-03)', () => {
  const at = new Date('2026-11-06T09:05:42Z')

  it('names the symbol, the timeframe and the minute', () => {
    expect(imageFileName('BTC-USD', '15m', at)).toBe('BTC-USD-15m-20261106-0905.png')
  })

  it('keeps a symbol with a slash or spaces safe for a file system', () => {
    expect(imageFileName('EUR/USD', 'reference', at)).toBe('EUR_USD-reference-20261106-0905.png')
    expect(imageFileName(' BRK.B ', '1D', at)).toBe('BRK.B-1D-20261106-0905.png')
    expect(imageFileName('../../x', '1D', at)).toBe('x-1D-20261106-0905.png') // never a path, never a hidden file
  })

  it('falls back to a plain word when nothing safe is left', () => {
    expect(imageFileName('///', '???', at)).toBe('chart-chart-20261106-0905.png')
  })
})

describe('saveCanvasImage (05-03, M5.206)', () => {
  const created: string[] = []
  const revoked: string[] = []
  let clicked: { href: string; download: string }[] = []
  let requests = 0
  let paintCalls: string[] = []

  beforeEach(() => {
    created.length = 0
    revoked.length = 0
    clicked = []
    requests = 0
    paintCalls = []
    vi.useFakeTimers()
    vi.stubGlobal('fetch', () => {
      requests += 1
      return Promise.reject(new Error('the image must never be sent anywhere'))
    })
    URL.createObjectURL = (blob: Blob | MediaSource): string => {
      const url = `blob:local/${created.length}`
      created.push(url)
      void blob
      return url
    }
    URL.revokeObjectURL = (url: string): void => {
      revoked.push(url)
    }
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push({ href: this.href, download: this.download })
    })
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  const canvasOf = (blob: Blob | null, hasContext = true): HTMLCanvasElement => {
    const canvas = document.createElement('canvas')
    canvas.width = 800
    canvas.height = 400
    canvas.getContext = (() =>
      hasContext
        ? ({
            save: () => paintCalls.push('save'),
            restore: () => paintCalls.push('restore'),
            measureText: (text: string) => ({ width: text.length * 8 }),
            fillRect: (...args: number[]) => paintCalls.push(`fillRect(${args.join(',')})`),
            fillText: (text: string) => paintCalls.push(`fillText(${text})`),
            set font(value: string) {
              paintCalls.push(`font=${value}`)
            },
            set textBaseline(value: CanvasTextBaseline) {
              paintCalls.push(`textBaseline=${value}`)
            },
            set fillStyle(value: string | CanvasGradient | CanvasPattern) {
              paintCalls.push(`fillStyle=${String(value)}`)
            },
          } as unknown as CanvasRenderingContext2D)
        : null) as HTMLCanvasElement['getContext']
    canvas.toBlob = (callback, type) => {
      expect(type).toBe('image/png')
      callback(blob)
    }
    return canvas
  }

  it('hands the picture to the browser as a local file, then lets the address go', async () => {
    const saved = await saveCanvasImage(canvasOf(new Blob(['png'])), 'BTC-USD-15m.png')
    expect(saved).toBe(true)
    expect(clicked).toEqual([{ href: 'blob:local/0', download: 'BTC-USD-15m.png' }])
    expect(created).toHaveLength(1)
    expect(revoked).toEqual([])
    vi.runAllTimers()
    expect(revoked).toEqual(['blob:local/0'])
    expect(requests).toBe(0)
    expect(paintCalls).toContain(`fillText(${CHART_EXPORT_ATTRIBUTION})`)
  })

  it('stamps visible chart attribution before encoding the PNG', () => {
    const canvas = canvasOf(new Blob(['png']))
    expect(stampChartAttribution(canvas)).toBe(true)
    expect(paintCalls).toEqual(
      expect.arrayContaining([
        'save',
        expect.stringMatching(/^fillRect\(/),
        `fillText(${CHART_EXPORT_ATTRIBUTION})`,
        'restore',
      ]),
    )
  })

  it('leaves nothing behind in the page', async () => {
    await saveCanvasImage(canvasOf(new Blob(['png'])), 'a.png')
    expect(document.querySelectorAll('a[download]').length).toBe(0)
  })

  it('saves nothing when there is no canvas, or the canvas gave no picture', async () => {
    expect(await saveCanvasImage(null, 'a.png')).toBe(false)
    expect(await saveCanvasImage(canvasOf(null), 'a.png')).toBe(false)
    expect(clicked).toEqual([])
    expect(created).toEqual([])
  })

  it('refuses the export when compliant attribution cannot be rendered', async () => {
    expect(await saveCanvasImage(canvasOf(new Blob(['png']), false), 'a.png')).toBe(false)
    expect(clicked).toEqual([])
    expect(created).toEqual([])
  })
})
