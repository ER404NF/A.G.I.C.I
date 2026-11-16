import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { LoginResult } from '../../services/session.service'
import { LoginForm } from './login-form'

const OK: LoginResult = {
  kind: 'ok',
  user: { id: 'u1', email: 'o@example.com', isOwner: true },
}

function setup(result: LoginResult | Promise<LoginResult> = OK) {
  const submitLogin = vi.fn().mockReturnValue(Promise.resolve(result))
  const onSuccess = vi.fn()
  render(<LoginForm onSuccess={onSuccess} submitLogin={submitLogin} />)
  return { submitLogin, onSuccess, user: userEvent.setup() }
}

describe('LoginForm semantics (M2.11, M2.64)', () => {
  it('links visible labels to the inputs', () => {
    setup()
    expect((screen.getByLabelText('Username') as HTMLInputElement).id).toBe('username')
    expect(
      (
        screen.getByLabelText('Password', {
          selector: 'input',
        }) as HTMLInputElement
      ).id,
    ).toBe('password')
  })

  it('carries password-manager autofill metadata', () => {
    setup()
    const username = screen.getByLabelText('Username')
    const password = screen.getByLabelText('Password', { selector: 'input' })
    expect(username.getAttribute('autocomplete')).toBe('username')
    expect(username.getAttribute('name')).toBe('username')
    expect(password.getAttribute('autocomplete')).toBe('current-password')
    expect(password.getAttribute('type')).toBe('password')
  })

  it('submits with Enter and passes credentials exactly as typed (never trimmed)', async () => {
    const { submitLogin, onSuccess, user } = setup()
    await user.type(screen.getByLabelText('Username'), ' Owner@Example.com ')
    await user.type(
      screen.getByLabelText('Password', { selector: 'input' }),
      '  pw with spaces  {Enter}',
    )

    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1))
    expect(submitLogin).toHaveBeenCalledWith(' Owner@Example.com ', '  pw with spaces  ')
  })

  it('never blocks paste into either field', async () => {
    const { user } = setup()
    const username = screen.getByLabelText('Username')
    const password = screen.getByLabelText('Password', { selector: 'input' })

    await user.click(username)
    await user.paste('pasted-user@example.com')
    await user.click(password)
    await user.paste('pasted-password')
    expect((username as HTMLInputElement).value).toBe('pasted-user@example.com')
    expect((password as HTMLInputElement).value).toBe('pasted-password')

    // and no handler cancels the native paste event
    const event = new Event('paste', { bubbles: true, cancelable: true })
    fireEvent(password, event)
    expect(event.defaultPrevented).toBe(false)
  })

  it('prevents duplicate submits while a request is in flight', async () => {
    let finish: (value: LoginResult) => void = () => undefined
    const pending = new Promise<LoginResult>((resolve) => (finish = resolve))
    const { submitLogin, onSuccess, user } = setup(pending)
    await user.type(screen.getByLabelText('Username'), 'a@b.co')
    await user.type(screen.getByLabelText('Password', { selector: 'input' }), 'pw')

    const button = screen.getByRole('button', { name: 'Sign in' })
    await user.click(button)
    expect(screen.getByRole('button', { name: 'Signing in…' }).hasAttribute('disabled')).toBe(true)
    expect(
      screen
        .getByRole('button', { name: 'Signing in…' })
        .closest('form')
        ?.getAttribute('aria-busy'),
    ).toBe('true')
    fireEvent.submit(button.closest('form') as HTMLFormElement) // even a forced second submit
    expect(submitLogin).toHaveBeenCalledTimes(1)

    finish(OK)
    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1))
  })
})

describe('LoginForm states (M2.12)', () => {
  it.each([
    ['invalid_credentials', 'The username or password is incorrect.'],
    ['rate_limited', 'Too many sign-in attempts. Try again later.'],
    [
      'service_unavailable',
      'Sign-in service is temporarily unavailable. Your credentials were not rejected. Try again.',
    ],
  ] as const)('renders the exact %s message as text in an alert', async (kind, message) => {
    const { user, onSuccess } = setup({ kind })
    await user.type(screen.getByLabelText('Username'), 'a@b.co')
    await user.type(screen.getByLabelText('Password', { selector: 'input' }), 'pw{Enter}')

    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(message))
    expect(onSuccess).not.toHaveBeenCalled()
    // the form is usable again for another attempt
    expect(screen.getByRole('button', { name: 'Sign in' }).hasAttribute('disabled')).toBe(false)
  })

  it('marks the fields invalid only for rejected credentials, never for an outage', async () => {
    const rejected = setup({ kind: 'invalid_credentials' })
    await rejected.user.type(screen.getByLabelText('Username'), 'a@b.co')
    await rejected.user.type(screen.getByLabelText('Password', { selector: 'input' }), 'x{Enter}')
    await waitFor(() =>
      expect(screen.getByLabelText('Username').getAttribute('aria-invalid')).toBe('true'),
    )
  })

  it('an outage does not flag the credentials as invalid', async () => {
    const { user } = setup({ kind: 'service_unavailable' })
    await user.type(screen.getByLabelText('Username'), 'a@b.co')
    await user.type(screen.getByLabelText('Password', { selector: 'input' }), 'x{Enter}')
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('not rejected'))
    expect(screen.getByLabelText('Username').getAttribute('aria-invalid')).toBeNull()
  })
})

describe('show/hide password (M2.112)', () => {
  it('toggles visibility without clearing the value and reports its state', async () => {
    const { user } = setup()
    const password = screen.getByLabelText('Password', {
      selector: 'input',
    }) as HTMLInputElement
    await user.type(password, 'secret')

    const toggle = screen.getByRole('button', { name: 'Show password' })
    expect(toggle.getAttribute('aria-pressed')).toBe('false')
    await user.click(toggle)
    expect(password.type).toBe('text')
    expect(password.value).toBe('secret')
    expect(screen.getByRole('button', { name: 'Hide password' }).getAttribute('aria-pressed')).toBe(
      'true',
    )

    await user.click(screen.getByRole('button', { name: 'Hide password' }))
    expect(password.type).toBe('password')
    expect(password.value).toBe('secret')
  })

  it('keeps Tab order username -> password -> toggle -> Sign in', async () => {
    const { user } = setup()
    await user.click(screen.getByLabelText('Username'))
    await user.tab()
    expect(document.activeElement).toBe(screen.getByLabelText('Password', { selector: 'input' }))
    await user.tab()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Show password' }))
    await user.tab()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Sign in' }))
  })
})
