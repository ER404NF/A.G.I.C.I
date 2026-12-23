import { describe, expect, it } from 'vitest'

// The glob-raw form (also used by no-web-storage.test.ts) reliably yields the
// file's source text under Vitest; a plain `./themes.css?raw` import does not.
const themesCss =
  (
    import.meta.glob('./themes.css', {
      eager: true,
      query: '?raw',
      import: 'default',
    }) as Record<string, string>
  )['./themes.css'] ?? ''

// M2.46 / M2.1 accessibility gates: normal text >= 4.5:1, and non-text UI
// (borders that identify a control, focus rings) >= 3:1 (WCAG 1.4.11).
// Computed from the real token values in themes.css with the WCAG 2.x
// relative-luminance formula, so a palette edit that breaks contrast fails
// here rather than in front of a user.

function parseTheme(selectorPattern: RegExp): Record<string, string> {
  const block = selectorPattern.exec(themesCss)?.[1] ?? ''
  const tokens: Record<string, string> = {}
  for (const match of block.matchAll(/--color-([a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;/g)) {
    tokens[match[1] as string] = match[2] as string
  }
  return tokens
}

const themes: Record<string, Record<string, string>> = {
  dark: parseTheme(/:root,\s*:root\[data-theme='dark'\]\s*\{([^}]*)\}/),
  light: parseTheme(/:root\[data-theme='light'\]\s*\{([^}]*)\}/),
  paper: parseTheme(/:root\[data-theme='paper'\]\s*\{([^}]*)\}/),
}

function channel(value: number): number {
  const s = value / 255
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
}

function luminance(hex: string): number {
  const n = Number.parseInt(hex.slice(1), 16)
  return (
    0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255)
  )
}

export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number]
  return (hi + 0.05) / (lo + 0.05)
}

const BACKGROUNDS = ['app-bg', 'panel-bg', 'surface', 'surface-elevated']
const TEXT_ROLES = ['text', 'text-secondary', 'text-muted']
const STATUS_ROLES = ['positive', 'negative', 'warning', 'danger', 'accent']

describe.each(Object.keys(themes))('%s theme contrast', (name) => {
  const t = themes[name] as Record<string, string>

  it('parsed every required semantic role (M2.42)', () => {
    for (const role of [
      'app-bg',
      'panel-bg',
      'surface',
      'surface-elevated',
      'border',
      'border-strong',
      'text',
      'text-secondary',
      'text-muted',
      'accent',
      'accent-hover',
      'positive',
      'negative',
      'warning',
      'danger',
      'focus-ring',
    ]) {
      expect(t[role], `${name}: --color-${role}`).toMatch(/^#[0-9a-f]{6}$/i)
    }
  })

  it.each(TEXT_ROLES.flatMap((text) => BACKGROUNDS.map((bg) => [text, bg])))(
    '%s on %s is >= 4.5:1',
    (text, bg) => {
      expect(
        contrast(t[text as string] as string, t[bg as string] as string),
      ).toBeGreaterThanOrEqual(4.5)
    },
  )

  it.each(
    STATUS_ROLES.flatMap((role) => ['app-bg', 'panel-bg', 'surface'].map((bg) => [role, bg])),
  )('status/accent text %s on %s is >= 4.5:1', (role, bg) => {
    expect(contrast(t[role as string] as string, t[bg as string] as string)).toBeGreaterThanOrEqual(
      4.5,
    )
  })

  it('accent-hover text and on-accent label stay readable', () => {
    expect(contrast(t['accent-hover'] as string, t['panel-bg'] as string)).toBeGreaterThanOrEqual(
      4.5,
    )
    expect(contrast(t['on-accent'] as string, t['accent'] as string)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(t['on-accent'] as string, t['accent-hover'] as string)).toBeGreaterThanOrEqual(
      4.5,
    )
  })

  it('control borders and the focus ring are >= 3:1 against the backgrounds (WCAG 1.4.11)', () => {
    for (const bg of ['app-bg', 'panel-bg']) {
      expect(contrast(t['border-strong'] as string, t[bg] as string)).toBeGreaterThanOrEqual(3)
      expect(contrast(t['focus-ring'] as string, t[bg] as string)).toBeGreaterThanOrEqual(3)
    }
  })
})

describe('contrast()', () => {
  it('matches the WCAG reference values', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 5)
    expect(contrast('#ffffff', '#ffffff')).toBeCloseTo(1, 5)
    expect(contrast('#767676', '#ffffff')).toBeCloseTo(4.54, 1)
  })
})
