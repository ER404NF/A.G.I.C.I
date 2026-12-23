import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { mockApi, NO_WATCHLISTS, SIGNED_IN, SIGNED_OUT, USER } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'

const NEW = {
  ...SIGNED_OUT,
  'GET /api/v1/setup/first-run': { status: 200, body: { desktop: true, owner_required: true } },
}
const READY = {
  ...SIGNED_OUT,
  'GET /api/v1/setup/first-run': { status: 200, body: { desktop: true, owner_required: false } },
}

function open(token: string | null) {
  window.history.replaceState(null, '', token ? `/setup#token=${token}` : '/setup')
  return renderApp('/setup')
}

async function fill(email: string, password: string, repeat = password) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Email'), email)
  await user.type(screen.getByLabelText('Password'), password)
  await user.type(screen.getByLabelText('Password again'), repeat)
  await user.click(screen.getByRole('button', { name: 'Create sign-in' }))
  return user
}

afterEach(() => window.history.replaceState(null, '', '/'))

describe('first start of the installed app', () => {
  it('creates the sign-in with the token, signs in, and welcomes', async () => {
    const calls = mockApi({
      ...NEW,
      ...NO_WATCHLISTS,
      'POST /api/v1/setup/owner': { status: 201, body: { email: 'me@example.com' } },
      'POST /api/v1/auth/login': { status: 200, body: { user: USER } },
    })
    open('one-time')
    await fill('me@example.com', 'long enough')

    expect(await screen.findByRole('heading', { name: 'Your sign-in is ready' })).toBeTruthy()
    expect(screen.getByText('All money here is virtual.')).toBeTruthy()
    expect(screen.getByText('This is not financial advice.')).toBeTruthy()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Next' }))
    const heading = screen.getByRole('heading', { name: 'Add your free Tiingo token' })
    expect(document.activeElement).toBe(heading)
    expect(screen.getByRole('button', { name: 'Skip for now' })).toBeTruthy()
    const created = calls.find((call) => call.path === '/api/v1/setup/owner')
    expect(await created?.request.json()).toEqual({
      token: 'one-time',
      email: 'me@example.com',
      password: 'long enough',
    })
  })

  it('takes the token out of the address bar', async () => {
    mockApi(NEW)
    open('one-time')
    await screen.findByLabelText('Email')
    await waitFor(() => expect(window.location.hash).toBe(''))
    expect(document.body.textContent).not.toContain('one-time')
  })

  it.each([
    ['nobody', 'long enough', 'long enough', /Enter an email address/, 'Email'],
    ['me@example.com', 'short', 'short', /at least 8 characters for/, 'Password'],
    ['me@example.com', 'long enough', 'long enougj', /not the same/, 'Password again'],
  ])('refuses %s / %s / %s before asking the server', async (email, pw, again, text, label) => {
    const calls = mockApi(NEW)
    open('one-time')
    await fill(email, pw, again)
    expect((await screen.findByRole('alert')).textContent).toMatch(text)
    const field = screen.getByLabelText(label)
    expect(field.getAttribute('aria-invalid')).toBe('true')
    expect(document.activeElement).toBe(field)
    expect(calls.some((call) => call.path === '/api/v1/setup/owner')).toBe(false)
  })

  it('explains a used link, an existing owner and an outage', async () => {
    let status = 503
    mockApi({
      ...NEW,
      'POST /api/v1/setup/owner': () => ({
        status,
        body: { error: { code: 'X', message: 'server text' } },
      }),
    })
    open('one-time')
    const user = await fill('me@example.com', 'long enough')
    expect(await screen.findByText(/did not answer/)).toBeTruthy()

    status = 409
    await user.click(screen.getByRole('button', { name: 'Create sign-in' }))
    expect(await screen.findByRole('link', { name: 'Go to the sign-in page' })).toBeTruthy()

    status = 403
    await user.click(screen.getByRole('button', { name: 'Create sign-in' }))
    expect(
      await screen.findByRole('heading', { name: 'Open the app from its shortcut' }),
    ).toBeTruthy()
  })

  it('without a token shows how to open the app, and no form', async () => {
    mockApi(NEW)
    open(null)
    expect(
      await screen.findByRole('heading', { name: 'Open the app from its shortcut' }),
    ).toBeTruthy()
    expect(screen.queryByLabelText('Email')).toBeNull()
  })

  it('sends / and /login here while there is no owner', async () => {
    mockApi(NEW)
    for (const path of ['/', '/login', '/app']) {
      const view = renderApp(path)
      await waitFor(() => expect(view.router.state.location.pathname).toBe('/setup'))
      view.unmount()
    }
  })

  it('is closed once an owner exists, and for a signed-in user', async () => {
    mockApi(READY)
    const later = open('old')
    await waitFor(() => expect(later.router.state.location.pathname).toBe('/login'))
    later.unmount()

    mockApi(SIGNED_IN)
    const inside = open('old')
    await waitFor(() => expect(inside.router.state.location.pathname).toBe('/app'))
  })

  it('says so when the app does not answer, instead of asking for a sign-in', async () => {
    mockApi({ ...SIGNED_OUT, 'GET /api/v1/setup/first-run': 'network' })
    open('one-time')
    expect(await screen.findByText('The app is not answering')).toBeTruthy()
    expect(screen.queryByLabelText('Email')).toBeNull()
  })
})
