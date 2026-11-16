import { useQueryClient } from '@tanstack/react-query'
import type { JSX } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { usePageTitle } from '../../hooks/use-page-title'
import { PRODUCT_NAME } from '../../lib/product'
import { postLoginDestination, RETURN_TO_PARAM } from '../../router/routes'
import { setSessionState } from '../../services/session.service'
import { LoginForm } from './login-form'

// M2.10: the ONLY screen an unauthenticated visitor sees. Deliberately bare:
// no marketing, ticker, news, chart, provider logos, sign-up or prices.
export function LoginPage(): JSX.Element {
  usePageTitle('Login')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()
  const returnTo = searchParams.get(RETURN_TO_PARAM)

  return (
    <main className="flex min-h-full flex-col items-center justify-center gap-8 bg-tp-app px-4 py-10">
      <h1 className="flex items-center gap-3 text-2xl font-semibold text-tp-text">
        <span
          aria-hidden="true"
          className="inline-block h-6 w-6 rotate-45 rounded-tp-sm bg-tp-accent"
        />
        {PRODUCT_NAME}
      </h1>

      <section
        aria-labelledby="sign-in-heading"
        className="w-full max-w-sm rounded-tp-lg border border-tp-line bg-tp-panel p-6 shadow-lg"
      >
        <h2 id="sign-in-heading" className="mb-4 text-xl font-semibold text-tp-text">
          Sign in
        </h2>
        <LoginForm
          onSuccess={({ user }) => {
            setSessionState(queryClient, { status: 'authenticated', user })
            void navigate(postLoginDestination(returnTo), { replace: true })
          }}
        />
      </section>

      <p className="text-sm text-tp-muted">private research workstation</p>
    </main>
  )
}
