// M5.206 (05-03): "Save chart image" turns the chart's own canvas into a PNG file on this device.
// Nothing is sent anywhere: the canvas becomes a local blob URL, the browser saves it, and the URL is
// released again. No request is made and no server is involved.

export const CHART_EXPORT_ATTRIBUTION = 'TradingView'

// M5.262/M7.131 step 36: the library's DOM attribution may not be part of `takeScreenshot()`.
// Stamp a clear attribution into the detached export canvas itself. If that cannot be done, export
// stays disabled for this attempt rather than silently producing a non-compliant image.
export function stampChartAttribution(canvas: HTMLCanvasElement): boolean {
  const context = canvas.getContext('2d')
  if (context === null) return false
  const fontSize = Math.max(12, Math.round(Math.min(canvas.width, canvas.height) * 0.018))
  const padding = Math.max(6, Math.round(fontSize * 0.5))
  context.save()
  context.font = `600 ${fontSize}px sans-serif`
  context.textBaseline = 'bottom'
  const width = context.measureText(CHART_EXPORT_ATTRIBUTION).width
  const left = Math.max(0, canvas.width - width - padding * 2)
  const top = Math.max(0, canvas.height - fontSize - padding * 2)
  context.fillStyle = 'rgba(19, 23, 34, 0.82)'
  context.fillRect(left, top, canvas.width - left, canvas.height - top)
  context.fillStyle = '#ffffff'
  context.fillText(CHART_EXPORT_ATTRIBUTION, left + padding, canvas.height - padding)
  context.restore()
  return true
}

export function imageFileName(symbol: string, label: string, now: Date): string {
  const safe = (text: string): string =>
    text.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._]+|[._]+$/g, '')
  const stamp = now.toISOString().slice(0, 16).replace(/[-:]/g, '').replace('T', '-')
  return `${safe(symbol) || 'chart'}-${safe(label) || 'chart'}-${stamp}.png`
}

// Resolves true when a file was handed to the browser, false when the canvas had nothing to save.
export function saveCanvasImage(
  canvas: HTMLCanvasElement | null,
  fileName: string,
): Promise<boolean> {
  return new Promise((resolve) => {
    if (canvas === null) {
      resolve(false)
      return
    }
    if (!stampChartAttribution(canvas)) {
      resolve(false)
      return
    }
    canvas.toBlob((blob) => {
      if (blob === null) {
        resolve(false)
        return
      }
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = fileName
      link.rel = 'noopener'
      document.body.append(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 0)
      resolve(true)
    }, 'image/png')
  })
}
