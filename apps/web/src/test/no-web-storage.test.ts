import { describe, expect, it } from 'vitest'

// M1.53's DoD gate ("no auth token stored in localStorage/sessionStorage")
// and M2.99's browser-storage audit. Web storage is allowed in exactly ONE
// module — `lib/ui-preferences.ts` — and only for two keys:
// `tp.ui.preferences.v1` (non-sensitive theme/density/sidebar state, M2.79) and
// `tp.chart.preferences.v1` (non-sensitive chart choices, M5.79).
// Every other file under `src/` must not reference it at all, so a future
// feature cannot quietly persist something else (a token, a "remember me",
// a provider key) without this test failing.
//
// Uses Vite's `import.meta.glob` (raw-string import), staying inside the
// browser-typed `tsconfig.app.json` project rather than `node:fs`.
const sourceFiles = import.meta.glob('../**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const ALLOWED_STORAGE_MODULES = ['../lib/ui-preferences.ts', '../lib/ui-preferences.test.ts']
const STORAGE_PATTERN = /\blocalStorage\b|\bsessionStorage\b|\bindexedDB\b/
// Writing `document.cookie` from app code would put something in JS-readable
// storage; tests may seed a fake CSRF cookie fixture.
const COOKIE_WRITE_PATTERN = /document\.cookie\s*=/

describe('browser storage audit', () => {
  it('references web storage only in the audited preferences module', () => {
    const violations = Object.entries(sourceFiles)
      .filter(([path]) => !path.endsWith('no-web-storage.test.ts'))
      .filter(([path]) => !ALLOWED_STORAGE_MODULES.includes(path))
      .filter(([, content]) => STORAGE_PATTERN.test(content))
      .map(([path]) => path)

    expect(violations).toEqual([])
  })

  it('app code (non-test) never writes document.cookie', () => {
    const offenders = Object.entries(sourceFiles)
      .filter(([path]) => !path.endsWith('.test.ts') && !path.endsWith('.test.tsx'))
      .filter(([, content]) => COOKIE_WRITE_PATTERN.test(content))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })

  it('the audited module uses exactly the two allowed storage keys', () => {
    const content = sourceFiles['../lib/ui-preferences.ts'] ?? ''
    const keys = [...content.matchAll(/['"`](tp\.[A-Za-z0-9_.-]+)['"`]/g)].map((m) => m[1])
    expect(new Set(keys)).toEqual(new Set(['tp.ui.preferences.v1', 'tp.chart.preferences.v1']))
    expect(content).not.toMatch(/sessionStorage|indexedDB/)
  })

  it('never stores anything credential-shaped through the preferences module', () => {
    const content = sourceFiles['../lib/ui-preferences.ts'] ?? ''
    // Comments may say "session cookie"; code must not name secrets.
    const code = content.replace(/\/\/.*$/gm, '')
    expect(code).not.toMatch(/password|secret|api[_-]?key|bearer|session[_-]?token/i)
  })

  it('no frontend code calls a market-data or model provider directly (M2.82)', () => {
    const forbidden =
      /data\.sec\.gov|alpaca\.markets|fred\.stlouisfed\.org|api\.gdeltproject\.org|coinbase\.com|kap\.org\.tr/
    const offenders = Object.entries(sourceFiles)
      .filter(([path]) => !path.endsWith('.test.ts') && !path.endsWith('.test.tsx'))
      .filter(([path]) => !path.endsWith('schema.d.ts'))
      .filter(([, content]) => forbidden.test(content))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })
})
