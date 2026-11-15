import { describe, expect, it } from 'vitest'

// M7.120 item 30 and M7.121 item 51: "timezone change preserves timestamp". A drawing stores exact UTC
// nanoseconds (bigint) and never reads a display time zone, so changing the zone cannot move it. That is a
// property of the SOURCE, so it is asserted over the source: no drawing module may format or convert a
// time through the viewer's zone, or depend on the chart's label zone logic.
const sources = import.meta.glob(['./*.ts', './**/*.tsx'], {
  eager: true,
  query: '?raw',
  import: 'default',
}) as Record<string, string>

const appSources = Object.entries(sources).filter(([path]) => !/\.test\.tsx?$/.test(path))

const ZONE_DEPENDENT =
  /\bIntl\b|timeZone|getTimezoneOffset|toLocale\w*String|\.get(Hours|Minutes|Day|Date|Month|FullYear)\(|chart-time|resolveDisplayZone|DisplayTimeZone/

describe('drawings never read the display time zone', () => {
  it('has sources to check', () => {
    expect(appSources.length).toBeGreaterThan(20)
  })

  it('no drawing module formats, converts or reads a zone-dependent date part', () => {
    const offenders = appSources
      .filter(([, content]) => ZONE_DEPENDENT.test(content))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })

  it('the only Date a drawing module builds is rendered as UTC ISO text', () => {
    for (const [path, content] of appSources) {
      for (const match of content.matchAll(/new Date\([^)]*\)\)?(\.\w+)?/g)) {
        expect(match[0], `${path}: ${match[0]}`).toMatch(/\.toISOString$/)
      }
    }
  })
})
