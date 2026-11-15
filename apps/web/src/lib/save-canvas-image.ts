// M5.206 (05-03): "Save chart image" turns the chart's own canvas into a PNG file on this device.
// Nothing is sent anywhere: the canvas becomes a local blob URL, the browser saves it, and the URL is
// released again. No request is made and no server is involved.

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
