import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

// M9.22 browser journey for the scheduled-events calendar against the REAL API and the database seeded
// by `scripts/e2e_seed_news.py`: three invented entries recorded through the product's own functions,
// one moved a day after it was first recorded, one only a window, one cancelled. Read-only. Self-skips
// when the owner env vars or the entries are missing.
const email = process.env.E2E_OWNER_EMAIL
const password = process.env.E2E_OWNER_PASSWORD

test.skip(!email || !password, 'needs a running backend and E2E_OWNER_EMAIL/E2E_OWNER_PASSWORD')

test.use({ viewport: { width: 1440, height: 900 } })

type Revision = {
  revision_number: number
  observed_at: string
  window_start: string
  window_end: string | null
  status: string
}
type Entry = {
  calendar_key: string
  first_recorded_at: string
  current: Revision
  history: Revision[]
}

async function signIn(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Username').fill(email!)
  await page.getByLabel('Password', { exact: true }).fill(password!)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/app/)
  await expect(page.getByRole('main')).toBeVisible()
}

async function calendar(page: Page, query = ''): Promise<Entry[]> {
  const response = await page.request.get(`/api/v1/scheduled-events?include_cancelled=true${query}`)
  expect(response.ok()).toBe(true)
  const body = (await response.json()) as { scheduled_events: Entry[] }
  return body.scheduled_events.filter((e) => e.calendar_key.startsWith('example-'))
}

async function openScheduled(page: Page): Promise<void> {
  const seeded = await calendar(page)
  test.skip(seeded.length < 3, 'calendar missing: run scripts/e2e_seed_news.py')
  await page.goto('/app/news')
  await page.getByRole('tab', { name: 'Scheduled' }).click()
  await expect(page.getByRole('list', { name: 'Scheduled events, soonest first' })).toBeVisible()
}

test('scheduled: a moved meeting shows where it was, a window stays a window, a cancelled entry waits to be asked for', async ({
  page,
}) => {
  await signIn(page)
  await openScheduled(page)
  const list = page.getByRole('list', { name: 'Scheduled events, soonest first' })
  const meeting = list
    .getByRole('listitem')
    .filter({ hasText: 'Example Central Bank policy meeting' })
  await expect(meeting).toContainText('Confirmed')
  await expect(meeting).toContainText('Central bank rate decision')
  await expect(meeting).toContainText(/Moved from \d{4}-\d{2}-\d{2} 19:00:00 UTC\./)
  await expect(meeting).toContainText('First recorded here')
  await expect(meeting).toContainText('Note: Moved a day, invented for the tests.')
  await meeting.getByText('History (2 revisions)').click()
  const history = meeting.getByRole('list', {
    name: 'History of Example Central Bank policy meeting (synthetic)',
  })
  await expect(history.getByRole('listitem')).toHaveCount(2)
  await expect(history.getByRole('listitem').first()).toContainText('Revision 1, recorded')

  const window = list.getByRole('listitem').filter({ hasText: 'quarterly report window' })
  await expect(window).toContainText('Expected')
  await expect(window).toContainText(
    /Scheduled for between .* UTC and .* UTC \(a window, not a time\)/,
  )

  // the cancelled release is not in the calendar until it is asked for
  await expect(list.getByRole('listitem').filter({ hasText: 'inflation release' })).toHaveCount(0)
  await page.getByLabel('Include cancelled').check()
  const cancelled = page
    .getByRole('list', { name: 'Scheduled events, soonest first' })
    .getByRole('listitem')
    .filter({ hasText: 'inflation release' })
  await expect(cancelled).toContainText('Cancelled')
  await expect(cancelled).toContainText('Was scheduled for')
  await expect(cancelled).toContainText('Was confirmed before.')
})

test('scheduled: no serious accessibility violations, light and dark', async ({ page }) => {
  await signIn(page)
  await openScheduled(page)
  await page.getByLabel('Include cancelled').check()
  for (const summary of await page.getByText('History (2 revisions)').all()) {
    await summary.click()
  }
  const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme })
    const results = await new AxeBuilder({ page }).include('main').withTags(tags).analyze()
    const blocking = results.violations
      .filter((v) => v.impact === 'serious' || v.impact === 'critical')
      .map((v) => ({ id: v.id, nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')) }))
    expect(blocking, `${scheme}: serious/critical axe violations`).toEqual([])
  }
})

// over real HTTP: the calendar as it stood between the first recording and the move
test('scheduled: a view from before the move still shows the time it had then', async ({
  page,
}) => {
  await signIn(page)
  const seeded = await calendar(page)
  const meeting = seeded.find((e) => e.calendar_key === 'example-meeting')
  test.skip(
    !meeting || meeting.history.length < 2,
    'calendar missing: run scripts/e2e_seed_news.py',
  )
  const [first, second] = meeting!.history as [Revision, Revision]
  expect(second.window_start).not.toBe(first.window_start)
  expect(Date.parse(second.observed_at)).toBeGreaterThan(Date.parse(first.observed_at))

  const at = async (moment: string): Promise<Entry | undefined> =>
    (await calendar(page, `&as_of=${encodeURIComponent(moment)}`)).find(
      (e) => e.calendar_key === 'example-meeting',
    )
  const before = new Date(Date.parse(first.observed_at) - 1000).toISOString()
  expect(await at(before)).toBeUndefined() // not on the calendar yet
  const early = await at(first.observed_at)
  expect(early?.current.window_start).toBe(first.window_start)
  expect(early?.history).toHaveLength(1)
  const late = await at(second.observed_at)
  expect(late?.current.window_start).toBe(second.window_start)
  expect(late?.history).toHaveLength(2)
})
