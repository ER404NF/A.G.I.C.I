import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it } from 'vitest'
import type { Exposure, ExposureEvent, ExposureStatus } from '../../services/exposure.service'
import { mockApi, SIGNED_IN, type ApiCall, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'
import { DESKTOP, setViewport } from '../../test/viewport'

const AT = '2026-12-20T09:00:00Z'
const API = '/api/v1/exposure'

const status = (extra: Partial<ExposureStatus> = {}): ExposureStatus => ({
  enabled: true,
  collecting: true,
  sources: [
    {
      source_id: 'nws_alerts',
      name: 'Weather alerts (NWS)',
      running: false,
      last_attempt_at: AT,
      last_success_at: AT,
      last_error: null,
      stale: false,
      zone_only_alerts: 7,
    },
  ],
  facility_years: [{ year: 2017, sites: 10119, saved_at: AT }],
  requests: [],
  limits: ['“No known site” does not mean “not exposed”.'],
  ...extra,
})

const quake: ExposureEvent = {
  event_id: 'e1',
  kind: 'EARTHQUAKE',
  source_event_id: 'ci1',
  title: 'M7.1 Example',
  started_at: '2019-07-06T03:19:53Z',
  ends_at: null,
  latitude: 35.8,
  longitude: -117.6,
  details: {},
  evidence: 'RECONSTRUCTED',
  has_map: true,
  sites: 2,
  holding_ids: ['h1'],
}

const site = (id: number, name: string, value: number, code: string, holding: string[] = []) => ({
  facility_id: id,
  name,
  city: 'Trona',
  state: 'CA',
  latitude: 35.7,
  longitude: -117.4,
  industry_code: code,
  industry: code === '212' ? 'Mining' : 'Power, gas and water utilities',
  value,
  owners: [{ name: `${name.toUpperCase()} INC`, share: '100' }],
  owner_note: null,
  holding_ids: holding,
})

const record = { evidence: 'RECONSTRUCTED' as const, source_updated_at: AT, observed_at: AT }
const exposure: Exposure = {
  event_id: 'e1',
  kind: 'EARTHQUAKE',
  source_event_id: 'ci1',
  title: 'M7.1 Example',
  started_at: '2019-07-06T03:19:53Z',
  ends_at: null,
  latitude: 35.8,
  longitude: -117.6,
  details: {},
  as_of: null,
  evidence: 'RECONSTRUCTED',
  event_record: record,
  footprint_record: record,
  facility_record: { ...record, source_updated_at: null },
  facility_year: 2017,
  years: [{ year: 2017, available: true }],
  footprints: [
    {
      footprint_id: 'f1',
      product_id: 'atlas/ci1',
      product_version: '1',
      review_status: null,
      source_updated_at: AT,
      observed_at: AT,
      evidence: 'RECONSTRUCTED',
      skipped_reason: null,
      used: true,
    },
  ],
  minimum: 4,
  sites: [site(1, 'Salt Works', 7.2, '212', ['h1']), site(2, 'Power Station', 5.1, '221')],
  holdings: [
    {
      holding_id: 'h1',
      name: 'Salt Co',
      ticker: null,
      weight: null,
      sites: 1,
      highest: 7.2,
      known_later: true,
    },
  ],
  unmatched_owners: [{ name: 'POWER STATION INC', sites: 1 }],
  industries: [
    { code: '212', name: 'Mining', sites: 1 },
    { code: '221', name: 'Power, gas and water utilities', sites: 1 },
  ],
  coverage: {
    sites_in_year: 10119,
    sites_without_location: 0,
    sites_in_mapped_area: 646,
    sites_affected: 2,
    affected_without_owner: 0,
    holdings: 1,
    holdings_without_match: 0,
  },
  limits: ['Being inside an affected area is not proof of damage.'],
}

const holding = {
  holding_id: 'h1',
  name: 'Salt Co',
  ticker: null,
  weight: null,
  added_at: AT,
  matches: [],
}

function routes(extra: Record<string, MockResponder> = {}): Record<string, MockResponder> {
  return {
    ...SIGNED_IN,
    'GET /api/v1/meta/capabilities': { status: 200, body: { capabilities: [] } },
    [`GET ${API}/status`]: { status: 200, body: status() },
    [`GET ${API}/holdings`]: { status: 200, body: { holdings: [holding] } },
    [`GET ${API}/events`]: { status: 200, body: { events: [quake] } },
    [`GET ${API}/events/e1`]: { status: 200, body: exposure },
    [`GET ${API}/footprints/f1/map`]: {
      status: 200,
      body: { bands: [{ value: 7, boxes: [[-118, 35, -117, 36]] }], areas: [] },
    },
    [`GET ${API}/holdings/h1/suggestions`]: {
      status: 200,
      body: {
        owners: [{ name: 'SALT CO INC', sites: 1, newest_year: 2023, reason: 'SAME_NAME' }],
      },
    },
    ...extra,
  }
}

const sent = (calls: ApiCall[], method: string, path: string) =>
  calls.filter((call) => call.method === method && call.path === `${API}${path}`)

beforeEach(() => setViewport(DESKTOP))

describe('physical exposure page (ADR-0105)', () => {
  it('while off, says what turning it on does and turns on only when asked', async () => {
    const off = status({ enabled: false, facility_years: [] })
    const calls = mockApi(
      routes({
        [`GET ${API}/status`]: { status: 200, body: off },
        [`PUT ${API}/enabled`]: { status: 204 },
      }),
    )
    renderApp('/app/exposure')
    const button = await screen.findByRole('button', { name: 'Turn on physical exposure' })
    expect(screen.getByText(/see this computer’s internet address/)).toBeTruthy()
    expect(screen.getByText(/around 300 MB/)).toBeTruthy()
    expect(sent(calls, 'PUT', '/enabled')).toHaveLength(0)
    expect(sent(calls, 'GET', '/events')).toHaveLength(0)
    await userEvent.click(button)
    await waitFor(() => expect(sent(calls, 'PUT', '/enabled')).toHaveLength(1))
    expect(await sent(calls, 'PUT', '/enabled')[0]!.request.clone().json()).toEqual({
      enabled: true,
    })
  })

  it('shows the event on a map and as a table, with evidence, limits and filters', async () => {
    mockApi(routes())
    renderApp('/app/exposure')
    await userEvent.click(await screen.findByRole('button', { name: /M7.1 Example/ }))
    expect(await screen.findByRole('img', { name: /2 affected sites/ })).toBeTruthy()
    const table = within(screen.getByRole('region', { name: 'Affected sites table' }))
    expect(table.getByRole('row', { name: /Salt Works.*Mining.*7\.2.*100%.*Salt Co/ })).toBeTruthy()
    expect(screen.getAllByText('Reconstructed').length).toBeGreaterThan(3)
    expect(screen.getByText(/You added or matched it after the moment shown/)).toBeTruthy()
    expect(screen.getByText(/not proof of damage/)).toBeTruthy()
    expect(screen.getByText(/7 alerts name only forecast zones/)).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Industry'), '221')
    expect(screen.getByRole('heading', { name: 'Affected sites (1)' })).toBeTruthy()
    expect(table.queryByRole('row', { name: /Salt Works/ })).toBeNull()
  })

  it('links nothing until the person confirms it with a reason', async () => {
    const calls = mockApi(routes({ [`POST ${API}/matches`]: { status: 204 } }))
    renderApp('/app/exposure')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Find owner names for Salt Co' }))
    await user.click(await screen.findByRole('button', { name: 'Decide about SALT CO INC' }))
    const yes = screen.getByRole<HTMLButtonElement>('button', { name: 'Yes, this is Salt Co' })
    expect(yes.disabled).toBe(true)
    expect(sent(calls, 'POST', '/matches')).toHaveLength(0)
    await user.type(screen.getByLabelText('How do you know?'), 'Annual report')
    await user.click(yes)
    await waitFor(() => expect(sent(calls, 'POST', '/matches')).toHaveLength(1))
    expect(await sent(calls, 'POST', '/matches')[0]!.request.clone().json()).toEqual({
      holding_id: 'h1',
      owner_name: 'SALT CO INC',
      is_match: true,
      basis: 'Annual report',
      valid_from: null,
      valid_to: null,
    })
  })

  it('sends an owner search in the body, never in the address', async () => {
    const calls = mockApi(
      routes({ [`POST ${API}/owners/search`]: { status: 200, body: { owners: [] } } }),
    )
    renderApp('/app/exposure')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Find owner names for Salt Co' }))
    await user.type(screen.getByLabelText('Search EPA’s owner names'), 'Secretword')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('No owner name contains that.')).toBeTruthy()
    expect(calls.every((call) => !call.request.url.includes('Secretword'))).toBe(true)
  })

  it('says when a source is late, and when there is nothing to show', async () => {
    const late = status()
    late.sources[0]!.stale = true
    late.sources[0]!.last_error = 'The service could not be reached.'
    mockApi(
      routes({
        [`GET ${API}/status`]: { status: 200, body: late },
        [`GET ${API}/holdings`]: { status: 200, body: { holdings: [] } },
        [`GET ${API}/events`]: { status: 200, body: { events: [] } },
      }),
    )
    renderApp('/app/exposure')
    expect(await screen.findByText(/Some sources are late or did not answer/)).toBeTruthy()
    expect(await screen.findByText('No events saved yet.')).toBeTruthy()
    expect(await screen.findByText(/No holdings yet/)).toBeTruthy()
  })

  it('offers another try when the server does not answer', async () => {
    const failure = { error: { code: 'INTERNAL_ERROR', message: 'Broken.' } }
    mockApi(routes({ [`GET ${API}/events`]: { status: 500, body: failure } }))
    renderApp('/app/exposure')
    expect(
      await screen.findByText('The events could not be loaded', undefined, { timeout: 5000 }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy()
  })
})
