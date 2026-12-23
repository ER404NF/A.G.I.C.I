import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { mockApi, SIGNED_IN, SIGNED_OUT, type MockResponder } from '../../test/mock-api'
import { renderApp } from '../../test/render-with-providers'

const PATH = 'POST /api/v1/setup/reset-password'
const READY = {
  'GET /api/v1/setup/first-run': { status: 200, body: { desktop: true, owner_required: false } },
}

async function reset(routes: Record<string, MockResponder>, password = 'brand new one') {
  const calls = mockApi({ ...SIGNED_OUT, ...READY, ...routes })
  window.history.replaceState(null, '', '/setup#reset=once')
  const view = renderApp('/setup')
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('New password'), password)
  await user.type(screen.getByLabelText('New password again'), 'brand new one')
  await user.click(screen.getByRole('button', { name: 'Save new password' }))
  return { calls, view }
}

afterEach(() => window.history.replaceState(null, '', '/'))

describe('resetting the password from the Start menu link', () => {
  it('sets it with the token, removes the token from the address, and leads to sign-in', async () => {
    const { calls } = await reset({ [PATH]: { status: 204 } })
    expect(await screen.findByRole('heading', { name: 'Your password is changed' })).toBeTruthy()
    expect(window.location.hash).toBe('')
    const link = screen.getByRole('link', { name: 'Go to the sign-in page' })
    expect(link.getAttribute('href')).toBe('/login')
    const sent = calls.find((call) => call.path === '/api/v1/setup/reset-password')
    expect(await sent?.request.json()).toEqual({ token: 'once', password: 'brand new one' })
  })

  it('opens for a signed-in user too, and signs this browser out', async () => {
    const { view } = await reset({ ...SIGNED_IN, [PATH]: { status: 204 } })
    await userEvent.setup().click(await screen.findByRole('link', { name: /sign-in page/ }))
    await waitFor(() => expect(view.router.state.location.pathname).toBe('/login'))
    expect(await screen.findByLabelText('Username')).toBeTruthy()
  })

  it('says what to do when the link is used or too old', async () => {
    await reset({ [PATH]: { status: 403 } })
    expect(await screen.findByRole('heading', { name: 'This link no longer works' })).toBeTruthy()
    expect(document.body.textContent).toContain('Open “Reset A.G.I.C.I. password”')
    expect(document.body.textContent).toContain('Your password was not changed')
  })

  it('checks the two passwords before asking, and keeps the form after an outage', async () => {
    const { calls, view } = await reset({ [PATH]: 'network' }, 'brand new two')
    expect(await screen.findByText('The two passwords are not the same.')).toBeTruthy()
    expect(calls.some((call) => call.path === '/api/v1/setup/reset-password')).toBe(false)
    view.unmount()

    await reset({ [PATH]: 'network' })
    expect(await screen.findByText(/did not answer/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Save new password' })).toBeTruthy()
  })

  it('is explained on the sign-in page', async () => {
    mockApi({ ...SIGNED_OUT, ...READY })
    renderApp('/login')
    expect(await screen.findByText('Forgot your password?')).toBeTruthy()
    expect(document.body.textContent).toContain('“Reset A.G.I.C.I. password” from the Start menu')
  })
})
