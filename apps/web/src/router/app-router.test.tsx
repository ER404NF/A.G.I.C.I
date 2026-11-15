import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { queryKeys } from '../api/query-keys'
import { setUnauthorizedHandler, unauthorizedMiddleware } from '../api/unauthorized'
import { mockApi, SIGNED_IN, SIGNED_OUT, USER } from '../test/mock-api'
import { renderApp } from '../test/render-with-providers'

async function fillAndSubmit(username = 'owner@example.com', password = 'pw') {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Username'), username)
  await user.type(screen.getByLabelText('Password'), password)
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
}

describe('protected routes (M2.1 product-shell gates)', () => {
  it('sends an unauthenticated visitor from /app to /login, remembering a safe return path', async () => {
    mockApi(SIGNED_OUT)
    const { router } = renderApp('/app')

    expect(await screen.findByRole('heading', { name: 'Sign in' })).toBeTruthy()
    expect(router.state.location.pathname).toBe('/login')
    expect(router.state.location.search).toBe('?returnTo=%2Fapp')
  })

  it('a valid existing session skips /login and enters /app', async () => {
    mockApi(SIGNED_IN)
    const { router } = renderApp('/login')

    expect(await screen.findByRole('heading', { name: 'Search markets' })).toBeTruthy()
    expect(router.state.location.pathname).toBe('/app')
  })

  it('the root path is an auth-aware redirect in both directions', async () => {
    mockApi(SIGNED_IN)
    const signedIn = renderApp('/')
    await waitFor(() => expect(signedIn.router.state.location.pathname).toBe('/app'))
    signedIn.unmount()

    mockApi(SIGNED_OUT)
    const signedOut = renderApp('/')
    await waitFor(() => expect(signedOut.router.state.location.pathname).toBe('/login'))
  })

  it('unknown URLs fall through the same redirect', async () => {
    mockApi(SIGNED_OUT)
    const { router } = renderApp('/definitely/not/a/page')
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
  })
})

describe('fail closed when the session cannot be verified (M2.8)', () => {
  it.each([
    ['a network failure', 'network' as const],
    [
      'a 503',
      {
        status: 503,
        body: { error: { code: 'SERVICE_UNAVAILABLE', message: 'x' } },
      },
    ],
  ])(
    '%s shows a retryable unavailable state, not protected content and not /login',
    async (_n, r) => {
      let healthy = false
      mockApi({
        'GET /api/v1/auth/me': () => (healthy ? { status: 200, body: USER } : r),
      })
      const { router } = renderApp('/app')

      expect(await screen.findByText('Cannot verify your session')).toBeTruthy()
      expect(screen.queryByRole('heading', { name: 'Search markets' })).toBeNull()
      expect(router.state.location.pathname).toBe('/app') // not bounced to /login

      healthy = true
      await userEvent.setup().click(screen.getByRole('button', { name: 'Try again' }))
      expect(await screen.findByRole('heading', { name: 'Search markets' })).toBeTruthy()
    },
  )
})

describe('login flow (M2.12)', () => {
  it('signs in and lands on /app', async () => {
    const calls = mockApi({
      ...SIGNED_OUT,
      'POST /api/v1/auth/login': { status: 200, body: { user: USER } },
    })
    const { router } = renderApp('/login')
    await fillAndSubmit('Owner@Example.com', '  spaced password  ')

    await waitFor(() => expect(router.state.location.pathname).toBe('/app'))
    expect(await screen.findByRole('heading', { name: 'Search markets' })).toBeTruthy()

    // M2.101: the username is passed as typed (the backend normalizes) and the
    // password is never trimmed or rewritten.
    const login = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/auth/login')
    expect(await login?.request.json()).toEqual({
      email: 'Owner@Example.com',
      password: '  spaced password  ',
    })
  })

  it('returns to the originally requested protected route when it is safe', async () => {
    mockApi({
      ...SIGNED_OUT,
      'POST /api/v1/auth/login': { status: 200, body: { user: USER } },
    })
    const { router } = renderApp('/login?returnTo=%2Fapp%2Fnews')
    await fillAndSubmit()
    await waitFor(() => expect(router.state.location.pathname).toBe('/app/news'))
  })

  it.each(['https://evil.example', '//evil.example', '/login', 'javascript:alert(1)'])(
    'ignores the unsafe return path %s and goes to /app',
    async (unsafe) => {
      mockApi({
        ...SIGNED_OUT,
        'POST /api/v1/auth/login': { status: 200, body: { user: USER } },
      })
      const { router } = renderApp(`/login?returnTo=${encodeURIComponent(unsafe)}`)
      await fillAndSubmit()
      await waitFor(() => expect(router.state.location.pathname).toBe('/app'))
    },
  )

  it.each([
    [401, 'The username or password is incorrect.'],
    [422, 'The username or password is incorrect.'],
    [429, 'Too many sign-in attempts. Try again later.'],
    [
      503,
      'Sign-in service is temporarily unavailable. Your credentials were not rejected. Try again.',
    ],
  ])('shows the exact message for HTTP %s and stays on /login', async (status, message) => {
    mockApi({
      ...SIGNED_OUT,
      'POST /api/v1/auth/login': { status, body: { error: {} } },
    })
    const { router } = renderApp('/login')
    await fillAndSubmit()
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(message))
    expect(router.state.location.pathname).toBe('/login')
  })

  it('an outage (network failure) is never reported as rejected credentials', async () => {
    mockApi({ ...SIGNED_OUT, 'POST /api/v1/auth/login': 'network' })
    renderApp('/login')
    await fillAndSubmit()
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Your credentials were not rejected'),
    )
  })
})

describe('sign-out and stale sessions', () => {
  it('signs out through the API, returns to /login and does not restore the protected view', async () => {
    let signedIn = true
    mockApi({
      'GET /api/v1/auth/me': () =>
        signedIn ? { status: 200, body: USER } : { status: 401, body: { error: {} } },
      'POST /api/v1/auth/logout': () => {
        signedIn = false
        return { status: 204 }
      },
    })
    const { router } = renderApp('/app')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Open profile menu' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }))

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(screen.queryByRole('heading', { name: 'Search markets' })).toBeNull()

    // "Back" onto /app re-runs the protected loader, which now fails closed.
    void router.navigate('/app')
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
  })

  it('a cleared session in the cache sends a mounted protected route to /login (confirmed 401)', async () => {
    mockApi(SIGNED_IN)
    const { router, queryClient } = renderApp('/app')
    await screen.findByRole('heading', { name: 'Search markets' })

    queryClient.setQueryData(queryKeys.session, { status: 'unauthenticated' })

    await waitFor(() => expect(router.state.location.pathname).toBe('/login'))
    expect(router.state.location.search).toBe('?returnTo=%2Fapp')
  })
})

describe('unauthorizedMiddleware (M2.8 / M2.110)', () => {
  const invoke = (url: string, status: number) =>
    unauthorizedMiddleware.onResponse?.({
      response: { status, url } as Response,
    } as Parameters<NonNullable<typeof unauthorizedMiddleware.onResponse>>[0])

  it('fires for a 401 on a protected endpoint only', () => {
    const handler = vi.fn()
    setUnauthorizedHandler(handler)

    invoke('http://x/api/v1/jobs/self-test', 401)
    expect(handler).toHaveBeenCalledTimes(1)

    invoke('http://x/api/v1/auth/me', 401) // "not signed in" is normal here
    invoke('http://x/api/v1/auth/login', 401) // "wrong credentials"
    invoke('http://x/api/v1/jobs/self-test', 500)
    invoke('http://x/api/v1/jobs/self-test', 200)
    expect(handler).toHaveBeenCalledTimes(1)
    setUnauthorizedHandler(null)
  })

  it('does nothing when no handler is registered', () => {
    setUnauthorizedHandler(null)
    expect(() => invoke('http://x/api/v1/jobs/self-test', 401)).not.toThrow()
  })
})
