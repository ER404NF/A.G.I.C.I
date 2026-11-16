import { Eye, EyeOff } from 'lucide-react'
import { useState, type FormEvent, type JSX } from 'react'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { Spinner } from '../../components/ui/spinner'
import { login, type LoginResult } from '../../services/session.service'
import { LOGIN_MESSAGES, type LoginFormStatus } from './login.types'

export interface LoginFormProps {
  // Called once, after a session was created (`SESSION_CREATED`).
  onSuccess: (result: Extract<LoginResult, { kind: 'ok' }>) => void
  // Injectable for tests; defaults to the real M1 login call.
  submitLogin?: typeof login
}

const ERROR_BY_STATUS: Partial<Record<LoginFormStatus, string>> = {
  INVALID_CREDENTIALS: LOGIN_MESSAGES.INVALID_CREDENTIALS,
  RATE_LIMITED: LOGIN_MESSAGES.RATE_LIMITED,
  SERVICE_UNAVAILABLE: LOGIN_MESSAGES.SERVICE_UNAVAILABLE,
}

// M2.11: native <form>, visible labels, browser/password-manager autofill
// (`autoComplete`), paste never blocked, no CAPTCHA. Tab order is
// username -> password -> (show password) -> Sign in; Enter submits.
export function LoginForm({ onSuccess, submitLogin = login }: LoginFormProps): JSX.Element {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [status, setStatus] = useState<LoginFormStatus>('IDLE')

  const submitting = status === 'SUBMITTING'
  const error = ERROR_BY_STATUS[status]
  const invalid = status === 'INVALID_CREDENTIALS'

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (submitting) return
    setStatus('SUBMITTING')
    const result = await submitLogin(username, password)
    switch (result.kind) {
      case 'ok':
        setStatus('SESSION_CREATED')
        onSuccess(result)
        return
      case 'invalid_credentials':
        setStatus('INVALID_CREDENTIALS')
        return
      case 'rate_limited':
        setStatus('RATE_LIMITED')
        return
      case 'service_unavailable':
        setStatus('SERVICE_UNAVAILABLE')
        return
    }
  }

  return (
    <form
      onSubmit={(event) => void handleSubmit(event)}
      aria-busy={submitting}
      noValidate
      className="flex flex-col gap-4"
    >
      <Field id="username" label="Username">
        <Input
          id="username"
          name="username"
          type="text"
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          required
          value={username}
          onChange={(event) => setUsername(event.target.value)}
          invalid={invalid}
          aria-describedby={error ? 'login-error' : undefined}
        />
      </Field>

      <Field id="password" label="Password">
        <div className="relative">
          <Input
            id="password"
            name="password"
            type={showPassword ? 'text' : 'password'}
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            invalid={invalid}
            aria-describedby={error ? 'login-error' : undefined}
            className="pr-12"
          />
          {/* Native toggle (M2.112): never clears the value, keyboard reachable,
              focus stays where the user put it. */}
          <button
            type="button"
            onClick={() => setShowPassword((shown) => !shown)}
            aria-pressed={showPassword}
            aria-label={showPassword ? 'Hide password' : 'Show password'}
            className="tp-target absolute right-0 top-0 inline-flex h-full items-center justify-center rounded-tp-md px-3 text-tp-text-2 hover:text-tp-text"
          >
            {showPassword ? (
              <EyeOff aria-hidden="true" className="h-5 w-5" />
            ) : (
              <Eye aria-hidden="true" className="h-5 w-5" />
            )}
          </button>
        </div>
      </Field>

      {/* Text, not colour alone; announced when it appears (M2.111). The
          region always exists so the announcement is reliable. */}
      <div id="login-error" role="alert" className="min-h-6 text-sm text-tp-danger">
        {error}
      </div>

      <Button type="submit" variant="primary" size="lg" disabled={submitting}>
        {submitting && <Spinner />}
        {submitting ? 'Signing in…' : 'Sign in'}
      </Button>
    </form>
  )
}
