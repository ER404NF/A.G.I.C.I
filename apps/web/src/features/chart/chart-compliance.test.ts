import { describe, expect, it } from 'vitest'
import packageJson from '../../../package.json?raw'
import indexHtml from '../../../index.html?raw'
import lockfile from '../../../../../pnpm-lock.yaml?raw'
import notice from '../../../../../NOTICE?raw'

// M5.239 items 1-7 (version and compliance) and 187-190 (integrity): facts about the SOURCE and the
// dependency declaration that a reviewer would otherwise have to grep for. Like the browser-storage
// audit, this reads raw source through Vite's glob so it stays inside the browser-typed project.
const sourceFiles = import.meta.glob('../../**/*.{ts,tsx}', {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const appSources = Object.entries(sourceFiles).filter(
  ([path]) => !/\.test\.tsx?$/.test(path) && !path.includes('/test/'),
)

function controllerSource(): string {
  const entry = Object.entries(sourceFiles).find(([path]) =>
    path.endsWith('chart-engine/lwc-controller.ts'),
  )
  return entry?.[1] ?? ''
}

function offenders(pattern: RegExp): string[] {
  return appSources.filter(([, content]) => pattern.test(content)).map(([path]) => path)
}

const dependencies = (JSON.parse(packageJson) as { dependencies: Record<string, string> })
  .dependencies

describe('Lightweight Charts version and licence (M5.1-M5.6)', () => {
  it('is pinned to exactly 5.2.1: no range, tag, branch or URL (items 1, 7)', () => {
    expect(dependencies['lightweight-charts']).toBe('5.2.1')
  })

  it('the lockfile resolves that one version and no other (items 1, 7)', () => {
    const versions = new Set(
      [...lockfile.matchAll(/^\s+lightweight-charts@([^:\s]+):/gm)].map((m) => m[1]),
    )
    expect([...versions]).toEqual(['5.2.1'])
  })

  it('the chart factory builds every series with the v5 addSeries (item 2)', () => {
    const controller = controllerSource()
    expect(controller).toMatch(/\.addSeries\(CandlestickSeries/)
    expect(controller).toMatch(/\.addSeries\(HistogramSeries/)
  })

  it('no source uses the removed v4 series factories (item 3)', () => {
    expect(offenders(/\.add(Candlestick|Line|Area|Bar|Histogram|Baseline)Series\s*\(/)).toEqual([])
  })

  it('the controller switches the attribution logo on in its options (item 4)', () => {
    const controller = controllerSource()
    expect(controller).toMatch(/attributionLogo:\s*true/)
    expect(offenders(/attributionLogo:\s*false/)).toEqual([])
  })

  it('only the controller and the drawings primitive import the library (M5.238 engine isolation)', () => {
    const importers = appSources
      .filter(([, content]) => /from ['"]lightweight-charts['"]/.test(content))
      .map(([path]) => path.replace(/^.*\/features\/chart\//, '').replace(/^\.\//, ''))
      .sort()
    expect(importers).toEqual([
      'chart-engine/lwc-controller.ts',
      'chart-engine/lwc-drawings-primitive.ts',
    ])
  })

  it('the repository NOTICE carries the Lightweight Charts attribution (item 5)', () => {
    expect(notice).toContain('TradingView Lightweight Charts')
    expect(notice).toContain('Copyright (c) TradingView, Inc.')
    expect(notice).toContain('https://www.tradingview.com/')
  })

  it('nothing loads the library or any script from a CDN or a master build (items 6, 7)', () => {
    expect(indexHtml).not.toMatch(/<script[^>]+src=["']https?:/i)
    expect(indexHtml).not.toMatch(/<link[^>]+href=["']https?:[^>]*\.(js|css)/i)
    expect(
      offenders(/unpkg\.com|jsdelivr|cdnjs|cdn\.tradingview|import\s*\(\s*['"]https?:/),
    ).toEqual([])
    for (const [name, spec] of Object.entries(dependencies)) {
      expect(spec, name).not.toMatch(/^(github:|git\+|https?:|file:|link:)|#|\bnext\b|\bmaster\b/)
    }
  })
})

describe('integrity of what the chart page ships (M5.239 items 187-190)', () => {
  it('no source writes raw HTML, so an instrument name can only ever be text (item 187)', () => {
    expect(
      offenders(
        /dangerouslySetInnerHTML|\.innerHTML\s*=|\.outerHTML\s*=|insertAdjacentHTML|document\.write\(/,
      ),
    ).toEqual([])
  })

  it('no source evaluates a string as code (item 189)', () => {
    expect(offenders(/\beval\s*\(|new\s+Function\s*\(|setTimeout\s*\(\s*['"`]/)).toEqual([])
  })

  it('only the declared public setting is read from the build environment (item 190)', () => {
    const names = appSources.flatMap(([, content]) =>
      [...content.matchAll(/import\.meta\.env\.([A-Z_]+)/g)].map((m) => m[1] ?? ''),
    )
    expect(new Set(names)).toEqual(new Set(['VITE_PRODUCT_NAME', 'DEV']))
    expect(names.filter((n) => /KEY|SECRET|TOKEN|PASSWORD/.test(n))).toEqual([])
  })
})
