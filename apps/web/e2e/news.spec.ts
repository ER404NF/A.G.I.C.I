import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M9 browser journey against the REAL API and the database seeded by `scripts/e2e_seed_news.py`: two
// invented sources ("Example Central Bank" and "Example Daily", both labelled synthetic) and five
// invented headlines pushed through the product's own `observe_item` code, including a correction, a
// publisher time with no zone and a hostile link. Read-only, so it does not race the other specs.
// Self-skips when the owner env vars or the news seed are missing.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

test.use({ viewport: { width: 1440, height: 900 } })

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

async function openNews(page: Page): Promise<void> {
  const response = await page.request.get('/api/v1/news?limit=100')
  const body = (await response.json()) as { items?: { source_id: string }[] }
  const seeded = body.items?.some((item) => item.source_id === 'example_daily')
  test.skip(!seeded, 'news seed missing: run scripts/e2e_seed_news.py against the E2E db')
  await page.goto('/app/news')
  await expect(page.getByRole('heading', { name: 'News', level: 1 })).toBeVisible()
  await expect(page.getByRole('list', { name: 'News, newest first' })).toBeVisible()
}

function card(page: Page, title: string) {
  return page.getByRole('listitem').filter({ has: page.getByText(title) })
}

test('news: headlines show who published them and two different times', async ({ page }) => {
  await signIn(page)
  await openNews(page)

  // the five invented stories; the SEC filings seeded beside them have their own test below
  await page.getByLabel('Search headlines').fill('(synthetic)')
  const feed = page.getByRole('list', { name: 'News, newest first' })
  await expect(feed.getByRole('listitem')).toHaveCount(5)

  // newest first: the unsafe-link story was first seen last
  await expect(feed.getByRole('listitem').first()).toContainText('a story with an unsafe link')

  // a central bank is an official source; a news publisher is not called one
  const bank = card(page, 'Example Central Bank holds its policy rate')
  await expect(bank).toContainText('Example Central Bank (synthetic)')
  await expect(bank).toContainText('Official')
  await expect(bank).toContainText('The Governing Council left the rate unchanged')
  await expect(bank).toContainText(/Published .* UTC\. First seen here .* UTC\./)
  const daily = card(page, 'Example Daily: markets steady after the decision')
  await expect(daily).not.toContainText('Official')
  // a retracted story stays in the feed, saying so
  await expect(daily).toContainText('Retracted')

  // the link is the source's own address with the feed's tracking tag removed
  const link = bank.getByRole('link', { name: /Example Central Bank holds its policy rate/ })
  await expect(link).toHaveAttribute('href', 'https://www.example.org/press/2026/policy-decision')
  await expect(link).toHaveAttribute('rel', /noopener/)

  // a hostile address is never turned into a link: the headline stays plain text
  const hostile = card(page, 'a story with an unsafe link')
  await expect(hostile).toBeVisible()
  await expect(hostile.getByRole('link')).toHaveCount(0)
  expect(await page.locator('a[href^="javascript:"]').count()).toBe(0)

  // a publisher time with no zone is shown as written, with no exact time invented for it
  const noZone = card(page, 'a story whose time has no zone')
  await expect(noZone).toContainText('(zone not stated)')

  // the corrected story says so
  const corrected = card(page, 'quarterly output rises 2.1%')
  await expect(corrected).toContainText('Updated by the publisher')
})

test('news: SEC filings are official items with the regulator’s time and a link to the filing', async ({
  page,
}) => {
  await signIn(page)
  await openNews(page)
  const probe = await page.request.get('/api/v1/news?q=Initech&limit=10')
  const seeded = ((await probe.json()) as { items?: unknown[] }).items?.length ?? 0
  test.skip(seeded === 0, 'filings not bridged: run scripts/e2e_seed_fundamentals.py')

  await page.getByLabel('Search headlines').fill('Initech Software Inc. filed')
  const feed = page.getByRole('list', { name: 'News, newest first' })
  await expect(feed.getByRole('listitem')).toHaveCount(6)
  const newest = feed.getByRole('listitem').first()
  await expect(newest).toContainText('Initech Software Inc. filed 8-K') // the latest filing
  await expect(newest).toContainText('SEC filings')
  await expect(newest).toContainText('Official')
  await expect(newest).toContainText('Regulatory filing') // the type of the event it is the source of
  await expect(newest).toContainText('Items: 2.02,9.01')
  // the regulator's acceptance time is the publication time; when this app first knew is another
  await expect(newest).toContainText(/Published 2026-06-10 13:30:00 UTC\. First seen here .* UTC\./)
  await expect(newest.getByRole('link', { name: /filed 8-K/ })).toHaveAttribute(
    'href',
    /^https:\/\/www\.sec\.gov\//,
  )
  await newest.getByRole('button', { name: /Details and versions/ }).click()
  const dialog = page.getByRole('dialog', { name: /Initech Software Inc\. filed 8-K/ })
  await expect(dialog).toContainText('official source')
  await expect(dialog).toContainText('Versions (1)')
  await expect(dialog).toContainText('keeps only the headline, snippet, link and a fingerprint')
  await page.keyboard.press('Escape')
})

test('news: the Events tab lists events by type, newest first, and says when a type has none', async ({
  page,
}) => {
  await signIn(page)
  await openNews(page)
  const probe = await page.request.get('/api/v1/events?limit=1')
  const seeded = ((await probe.json()) as { events?: unknown[] }).events?.length ?? 0
  test.skip(seeded === 0, 'events missing: run scripts/e2e_seed_fundamentals.py')

  await page.getByRole('tab', { name: 'Events' }).click()
  const list = page.getByRole('list', { name: 'Events, newest first' })
  await expect(list).toBeVisible()
  // the live-delivery journey (live-events.spec.ts) briefly adds an event of its own, in parallel
  const newest = list
    .locator(':scope > li')
    .filter({ hasNotText: 'Type decided by e2e.live' })
    .first()
  await expect(newest).toContainText('Initech Software Inc. filed 8-K')
  await expect(newest).toContainText('Type decided by sec.form_type')

  await page.getByLabel('Type of event').selectOption('REGULATORY_FILING')
  await expect(list.locator(':scope > li')).toHaveCount(6)
  await expect(list).toContainText('Regulatory filing')

  await page.getByLabel('Type of event').selectOption('EARNINGS')
  await expect(page.getByText('No events of this type')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filter' }).click()
  await expect(list).toBeVisible()
})

test('news: filters narrow the feed and say when nothing matches', async ({ page }) => {
  await signIn(page)
  await openNews(page)
  const feed = page.getByRole('list', { name: 'News, newest first' })

  // official sources: the invented central bank (and the SEC filings, when they are seeded), and
  // none of the invented newspaper's stories
  await page.getByLabel('Official sources only').check()
  await expect(feed).toContainText('Example Central Bank holds its policy rate')
  await expect(feed).not.toContainText('Example Daily')
  await page.getByLabel('Official sources only').uncheck()
  await expect(feed).toContainText('Example Daily: markets steady')

  await page.getByLabel('Changed after publishing').check()
  await expect(feed.getByRole('listitem')).toHaveCount(2) // the corrected headline and the retraction
  await expect(feed).toContainText('quarterly output rises 2.1%')
  await expect(feed).toContainText('markets steady after the decision')
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(feed).toContainText('Example Central Bank holds its policy rate')

  // search waits for a pause in typing, then asks the server
  await page.getByLabel('Search headlines').fill('steady')
  await expect(feed.getByRole('listitem')).toHaveCount(1)
  await expect(feed).toContainText('markets steady after the decision')

  // % and _ are text, not wildcards: "%" finds only the one headline that contains a percent sign,
  // and "_" (which no headline contains) finds nothing instead of everything
  await page.getByLabel('Search headlines').fill('%')
  await expect(feed.getByRole('listitem')).toHaveCount(1)
  await expect(feed).toContainText('quarterly output rises 2.1%')
  await page.getByLabel('Search headlines').fill('_')
  await expect(page.getByText('Nothing matches these filters')).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(feed).toContainText('Example Central Bank holds its policy rate')
})

test('news: more filters go through the event an item is, and say what they match', async ({
  page,
}) => {
  await signIn(page)
  await openNews(page)
  const feed = page.getByRole('list', { name: 'News, newest first' })
  const everything = await feed.locator(':scope > li').count()

  await page.getByRole('button', { name: 'More filters' }).click()
  await expect(
    page.getByText(/a headline that is not an event is not in those views/),
  ).toBeVisible()
  await expect(page.getByLabel('Country')).toBeVisible()
  await expect(page.getByLabel('Watchlist', { exact: true })).toBeVisible()

  // the type of an event: only items that ARE events of that type are left, each saying so
  await page.getByLabel('Type of event').selectOption('REGULATORY_FILING')
  await expect(feed.locator(':scope > li').first()).toContainText('Regulatory filing')
  const filings = feed.locator(':scope > li')
  const shown = await filings.count()
  expect(shown).toBeGreaterThan(0)
  expect(shown).toBeLessThan(everything)
  for (let i = 0; i < shown; i += 1) {
    await expect(filings.nth(i)).toContainText('Regulatory filing')
  }
  await expect(feed).not.toContainText('Example Daily')

  // a type with no events says so as a filter result, and a window in the far past matches nothing
  await page.getByLabel('Type of event').selectOption('EARNINGS')
  await expect(page.getByText('Nothing matches these filters')).toBeVisible()
  await page.getByLabel('Type of event').selectOption('Any')
  await expect(feed).toContainText('Example Central Bank holds its policy rate')
  await page.getByLabel('First seen until (UTC)').fill('2000-01-01T00:00')
  await expect(page.getByText('Nothing matches these filters')).toBeVisible()

  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page.getByLabel('Type of event')).toHaveCount(0)
  await expect(feed.locator(':scope > li')).toHaveCount(everything)
})

test('news: the filters fit a phone, however long a source or a market is called', async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await signIn(page)
  await openNews(page)
  await page.getByRole('button', { name: 'More filters' }).click()
  await expect(page.getByLabel('Type of event')).toBeVisible()
  const overflow = await page.evaluate(() => ({
    scroll: document.documentElement.scrollWidth,
    inner: window.innerWidth,
    wide: [...document.querySelectorAll('main *')]
      .filter((element) => element.getBoundingClientRect().right > window.innerWidth + 1)
      .map((element) => `${element.tagName}.${element.className}`.slice(0, 60)),
  }))
  expect(overflow.wide, 'elements wider than the screen').toEqual([])
  expect(overflow.scroll).toBeLessThanOrEqual(overflow.inner)
})

test('news: a correction keeps the first version and says when each was seen', async ({ page }) => {
  await signIn(page)
  await openNews(page)

  await page
    .getByRole('button', {
      name: /Details and versions of Example Daily: quarterly output rises 2\.1%/,
    })
    .click()
  const dialog = page.getByRole('dialog', { name: /quarterly output rises 2\.1%/ })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('Versions (2)')
  await expect(dialog).toContainText('Version 1')
  await expect(dialog).toContainText('Version 2')
  const versions = dialog.getByRole('list').last().getByRole('listitem')
  await expect(versions).toHaveCount(2)
  await expect(versions.nth(0)).toContainText('quarterly output rises (synthetic)')
  await expect(versions.nth(1)).toContainText('quarterly output rises 2.1% (synthetic)')
  await expect(dialog).toContainText('This is the time research uses')
  await expect(dialog).toContainText('Example Daily (synthetic)')
  await page.keyboard.press('Escape')
  await expect(dialog).toBeHidden()

  // a retraction is its own version, recorded by a person with a reason; the original is still there
  await page
    .getByRole('button', { name: /Details and versions of Example Daily: markets steady/ })
    .click()
  const retracted = page.getByRole('dialog', { name: /markets steady after the decision/ })
  await expect(retracted).toContainText('Versions (2)')
  const history = retracted.getByRole('list').last().getByRole('listitem')
  await expect(history.nth(0)).toContainText('seen in the feed')
  await expect(history.nth(0)).not.toContainText('Retracted')
  await expect(history.nth(1)).toContainText('Retracted')
  await expect(history.nth(1)).toContainText('recorded by a person')
  await expect(history.nth(1)).toContainText(
    'Note: Withdrawn by the publisher (synthetic test data).',
  )
  await page.keyboard.press('Escape')
  await expect(retracted).toBeHidden()

  // an item with no zone explains why no exact time is claimed
  await page
    .getByRole('button', {
      name: /Details and versions of Example Daily: a story whose time has no zone/,
    })
    .click()
  const odd = page.getByRole('dialog', { name: /a story whose time has no zone/ })
  await expect(odd).toContainText('no exact time claimed')
  await expect(odd).toContainText('the publisher gave no time zone, so no exact time is claimed')
  await expect(odd).toContainText('Versions (1)')
  await page.keyboard.press('Escape')
})

test('news: sources show their health, and a feed never read is not called healthy', async ({
  page,
}) => {
  await signIn(page)
  await openNews(page)

  await page.getByRole('tab', { name: 'Sources' }).click()
  const sources = page.getByRole('tabpanel')
  await expect(
    sources.getByRole('heading', { name: 'Federal Reserve press releases' }),
  ).toBeVisible()
  await expect(sources).toContainText('Last successful read never')
  await expect(sources).not.toContainText('Healthy')
})

test('news: no serious accessibility violations, light and dark', async ({ page }) => {
  await signIn(page)
  await openNews(page)
  const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    for (const tab of ['Headlines', 'Events', 'Sources', 'Headlines with every filter shown']) {
      const name = tab.startsWith('Headlines') ? 'Headlines' : tab
      await page.getByRole('tab', { name }).click()
      await expect(page.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true')
      if (tab.endsWith('shown')) {
        const more = page.getByRole('button', { name: 'More filters' })
        if ((await more.getAttribute('aria-expanded')) !== 'true') await more.click()
        await expect(page.getByLabel('Type of event')).toBeVisible()
      }
      const results = await new AxeBuilder({ page }).withTags(tags).analyze()
      const blocking = results.violations
        .filter((v) => v.impact === 'serious' || v.impact === 'critical')
        .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
      expect(blocking, `${scheme} / ${tab}: serious/critical axe violations`).toEqual([])
    }
  }
})
