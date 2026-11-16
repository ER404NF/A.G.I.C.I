import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppErrorBoundary } from './error-boundary'

function ThrowingChild(): never {
  throw new Error('boom')
}

describe('AppErrorBoundary', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('renders children when nothing throws', () => {
    render(
      <AppErrorBoundary>
        <p>fine</p>
      </AppErrorBoundary>,
    )
    expect(screen.getByText('fine')).toBeTruthy()
  })

  it('catches a render error, shows the fallback, and never exposes a raw stack trace (M1.17)', () => {
    // React itself also logs the error via console.error; spied (not
    // suppressed) so componentDidCatch's own logging call can be
    // asserted below without failing the test on noisy output.
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {})

    render(
      <AppErrorBoundary>
        <ThrowingChild />
      </AppErrorBoundary>,
    )

    expect(screen.getByRole('alert')).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Something went wrong' })).toBeTruthy()
    expect(screen.queryByText('boom')).toBeNull()
    expect(screen.queryByText(/at ThrowingChild/)).toBeNull()

    expect(consoleErrorSpy).toHaveBeenCalledWith(
      'AppErrorBoundary caught an error:',
      expect.any(Error),
      expect.any(String),
    )
  })
})
