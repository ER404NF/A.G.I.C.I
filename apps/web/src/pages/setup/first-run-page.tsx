import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type FormEvent, type JSX } from 'react'
import { Link, useLoaderData } from 'react-router'
import { Button } from '../../components/ui/button'
import { Field } from '../../components/ui/field'
import { Input } from '../../components/ui/input'
import { ProductHeading } from '../../components/ui/product-heading'
import { Spinner } from '../../components/ui/spinner'
import { usePageTitle } from '../../hooks/use-page-title'
import { ROUTES } from '../../router/routes'
import { createOwner } from '../../services/first-run.service'
import { login, setSessionState } from '../../services/session.service'
import { PasswordPair } from './password-pair'
import { ResetPassword } from './reset-password'
import { addressSecret, CARD, checkPasswords, PASSWORD_HINT, RESET_SHORTCUT } from './setup-shared'
import { Welcome } from './welcome'

function LinkProblem(): JSX.Element {
  return (
    <section aria-labelledby="link-heading" className={CARD}>
      <h2 id="link-heading" className="mb-3 text-xl font-semibold text-tp-text">
        Open the app from its shortcut
      </h2>
      <p className="text-tp-text-2">
        For your safety, the first sign-in can only be created from the window the app opens itself.
        Close the app, then open A.G.I.C.I. again from the Start menu or the desktop.
      </p>
    </section>
  )
}

type Problem = { field: 'email' | 'password' | 'repeat' | null; text: string }

function OwnerForm({
  token,
  onCreated,
  onLinkExpired,
}: {
  token: string
  onCreated: (signedIn: boolean) => void
  onLinkExpired: () => void
}): JSX.Element {
  const queryClient = useQueryClient()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [busy, setBusy] = useState(false)
  const [exists, setExists] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)

  function check(): Problem | null {
    if (!/^[^\s@]+@[^\s@]+$/.test(email.trim())) {
      return { field: 'email', text: 'Enter an email address, for example you@example.com.' }
    }
    return checkPasswords(password, repeat)
  }

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (busy) return
    const found = check()
    setProblem(found)
    if (found) {
      if (found.field) document.getElementById(`setup-${found.field}`)?.focus()
      return
    }
    setBusy(true)
    const result = await createOwner(token, email, password)
    if (result.kind === 'created') {
      const session = await login(email, password)
      if (session.kind === 'ok') {
        setSessionState(queryClient, { status: 'authenticated', user: session.user })
      }
      onCreated(session.kind === 'ok')
      return
    }
    setBusy(false)
    if (result.kind === 'link_expired') onLinkExpired()
    else if (result.kind === 'exists') setExists(true)
    else {
      setProblem({
        field: null,
        text:
          result.kind === 'refused'
            ? result.message
            : 'The app did not answer. Wait a moment and try again.',
      })
    }
  }

  return (
    <section aria-labelledby="owner-heading" className={CARD}>
      <h2 id="owner-heading" className="mb-3 text-xl font-semibold text-tp-text">
        Create your sign-in
      </h2>
      <p className="mb-4 text-sm text-tp-text-2">
        This sign-in exists only on this computer, and we never see it.{' '}
        <strong className="text-tp-text">No email can reset the password.</strong> If you forget it,
        open “{RESET_SHORTCUT}” from the Start menu on this computer.
      </p>
      <form onSubmit={(event) => void submit(event)} noValidate className="flex flex-col gap-4">
        <Field
          id="setup-email"
          label="Email"
          hint="Only the name you sign in with. No email is sent."
        >
          <Input
            id="setup-email"
            type="email"
            name="username"
            autoComplete="username"
            autoFocus
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            invalid={problem?.field === 'email'}
            aria-describedby={problem?.field === 'email' ? 'setup-problem' : undefined}
          />
        </Field>
        <PasswordPair
          hint={PASSWORD_HINT}
          password={password}
          repeat={repeat}
          onPassword={setPassword}
          onRepeat={setRepeat}
          problemField={problem?.field ?? null}
        />
        <div id="setup-problem" role="alert" className="min-h-6 text-sm text-tp-danger">
          {exists ? (
            <>
              A sign-in already exists on this computer.{' '}
              <Link to={ROUTES.login} className="font-semibold underline">
                Go to the sign-in page
              </Link>
            </>
          ) : (
            problem?.text
          )}
        </div>
        <Button type="submit" variant="primary" size="lg" disabled={busy}>
          {busy && <Spinner />}
          {busy ? 'Creating…' : 'Create sign-in'}
        </Button>
      </form>
    </section>
  )
}

// The first thing a new user sees: create the only sign-in, then a short welcome.
export function FirstRunPage(): JSX.Element {
  const { available } = useLoaderData() as { available: boolean }
  const [token] = useState(() => addressSecret('token'))
  const [resetToken] = useState(() => addressSecret('reset'))
  usePageTitle(resetToken ? 'New password' : 'First start')
  const [step, setStep] = useState<'form' | 'link' | 'welcome' | 'sign-in'>(token ? 'form' : 'link')

  // the token is not left in the address bar, the history or a screenshot
  useEffect(() => {
    if (window.location.hash) {
      window.history.replaceState(window.history.state, '', window.location.pathname)
    }
    // the launcher may open a new link in a window that already shows this page
    const reload = () => window.location.reload()
    window.addEventListener('hashchange', reload)
    return () => window.removeEventListener('hashchange', reload)
  }, [])

  return (
    <main className="flex min-h-full flex-col items-center justify-center gap-6 bg-tp-app px-4 py-10">
      <ProductHeading />
      {resetToken ? (
        <ResetPassword token={resetToken} />
      ) : !available ? (
        <section role="alert" className={CARD}>
          <h2 className="mb-3 text-xl font-semibold text-tp-text">The app is not answering</h2>
          <p className="text-tp-text-2">
            It may still be starting. Close it and open it again from its shortcut.
          </p>
        </section>
      ) : step === 'form' && token ? (
        <OwnerForm
          token={token}
          onCreated={(signedIn) => setStep(signedIn ? 'welcome' : 'sign-in')}
          onLinkExpired={() => setStep('link')}
        />
      ) : step === 'link' ? (
        <LinkProblem />
      ) : (
        <Welcome signedIn={step === 'welcome'} />
      )}
    </main>
  )
}
