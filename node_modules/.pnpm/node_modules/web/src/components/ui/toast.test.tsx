import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { TOAST_DURATION_MS, ToastProvider, useToast } from './toast'

function Trigger({ message }: { message: string }) {
  const { notify } = useToast()
  return <button onClick={() => notify(message)}>notify</button>
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('toast region (M2.59)', () => {
  it('announces politely, auto-dismisses and never takes focus', () => {
    render(
      <ToastProvider>
        <Trigger message="Theme saved" />
      </ToastProvider>,
    )
    const region = screen.getByRole('status')
    expect(region.getAttribute('aria-live')).toBe('polite')

    screen.getByText('notify').focus()
    act(() => screen.getByText('notify').click())
    expect(screen.getByText('Theme saved')).toBeTruthy()
    expect(document.activeElement).toBe(screen.getByText('notify')) // focus untouched

    act(() => vi.advanceTimersByTime(TOAST_DURATION_MS + 1))
    expect(screen.queryByText('Theme saved')).toBeNull()
  })

  it('keeps at most three toasts on screen', () => {
    render(
      <ToastProvider>
        <Trigger message="m" />
      </ToastProvider>,
    )
    for (let i = 0; i < 5; i++) act(() => screen.getByText('notify').click())
    expect(screen.getAllByText('m')).toHaveLength(3)
  })

  it('throws a clear error when used outside the provider', () => {
    const spy = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    expect(() => render(<Trigger message="x" />)).toThrow(
      'useToast must be used within ToastProvider',
    )
    spy.mockRestore()
  })
})
