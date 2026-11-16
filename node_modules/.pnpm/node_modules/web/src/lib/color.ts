// Small, pure colour helpers shared by the chart layers. Canvas drawing cannot read CSS variables and
// silently keeps the PREVIOUS fill when it is handed a colour it cannot parse, so anything that ends
// up in `fillStyle`/`strokeStyle` is checked here first.

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i

export function isHexColor(value: string): boolean {
  return HEX.test(value.trim())
}

// `#rgb` / `#rrggbb` / `#rrggbbaa` to `rgba(...)`, multiplying any alpha already present. Any other
// colour form is returned as it is rather than guessed at.
export function withAlpha(color: string, alpha: number): string {
  const match = HEX.exec(color.trim())
  if (match === null) return color
  let digits = match[1]!
  if (digits.length === 3) digits = digits.replace(/./g, (c) => c + c)
  const value = parseInt(digits.slice(0, 6), 16)
  const own = digits.length === 8 ? parseInt(digits.slice(6, 8), 16) / 255 : 1
  const combined = Math.round(alpha * own * 1000) / 1000
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${combined})`
}
