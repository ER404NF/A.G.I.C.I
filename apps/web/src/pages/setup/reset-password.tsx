import { useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent, type JSX } from 'react'
import { Link } from 'react-router'
import { Button } from '../../components/ui/button'
import { Spinner } from '../../components/ui/spinner'
import { clearPrivateData } from '../../router/auth-loader'
import { ROUTES } from '../../router/routes'
import { resetPassword } from '../../services/first-run.service'
import { setSessionState } from '../../services/session.service'
import { PasswordPair } from './password-pair'
import { CARD, checkPasswords, PASSWORD_HINT, RESET_SHORTCUT } from './setup-shared'

/** /setup#reset=<token>: a new password for the one account on this computer. */
export function ResetPassword({ token }: { token: string }): JSX.Element {
  const queryClient = useQueryClient()
  const [password, setPassword] = useState('')
  const [repeat, setRepeat] = useState('')
  const [busy, setBusy] = useState(false)
  const [step, setStep] = useState<'form' | 'done' | 'expired'>('form')
  const [problem, setProblem] = useState<{ field: string | null; text: string } | null>(null)

  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault()
    if (busy) return
    const found = checkPasswords(password, repeat)
    setProblem(found)
    if (found) {
      document.getElementById(`setup-${found.field}`)?.focus()
      return
    }
    setBusy(true)
    const result = await resetPassword(token, password)
    setBusy(false)
    if (result.kind === 'done') {
      // every session has ended, this browser's too
      clearPrivateData(queryClient)
      setSessionState(queryClient, { status: 'unauthenticated' })
      setPassword('')
      setRepeat('')
      setStep('done')
    } else if (result.kind === 'link_expired') setStep('expired')
    else setProblem({ field: null, text: result.message })
  }

  if (step === 'done') {
    return (
      <section role="status" className={CARD}>
        <h2 className="mb-3 text-xl font-semibold text-tp-text">Your password is changed</h2>
        <p className="mb-4 text-tp-text-2">Sign in with your email and the new password.</p>
        <Link
          to={ROUTES.login}
          className="tp-target inline-flex items-center rounded-tp-md bg-tp-accent px-5 font-semibold text-tp-on-accent"
        >
          Go to the sign-in page
        </Link>
      </section>
    )
  }
  if (step === 'expired') {
    return (
      <section role="alert" className={CARD}>
        <h2 className="mb-3 text-xl font-semibold text-tp-text">This link no longer works</h2>
        <p className="text-tp-text-2">
          A reset link works once and for 15 minutes. Open “{RESET_SHORTCUT}” from the Start menu
          again to get a new one. Your password was not changed.
        </p>
      </section>
    )
  }
  return (
    <section aria-labelledby="reset-heading" className={CARD}>
      <h2 id="reset-heading" className="mb-3 text-xl font-semibold text-tp-text">
        Choose a new password
      </h2>
      <p className="mb-4 text-sm text-tp-text-2">
        Your email, wallets and notes stay as they are. You will have to sign in again everywhere.
      </p>
      <form onSubmit={(event) => void submit(event)} noValidate className="flex flex-col gap-4">
        <PasswordPair
          label="New password"
          hint={PASSWORD_HINT}
          password={password}
          repeat={repeat}
          onPassword={setPassword}
          onRepeat={setRepeat}
          problemField={problem?.field ?? null}
          autoFocus
        />
        <div id="setup-problem" role="alert" className="min-h-6 text-sm text-tp-danger">
          {problem?.text}
        </div>
        <Button type="submit" variant="primary" size="lg" disabled={busy}>
          {busy && <Spinner />}
          {busy ? 'Saving…' : 'Save new password'}
        </Button>
      </form>
    </section>
  )
}
