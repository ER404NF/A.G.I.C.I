import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useOnThemeChange } from './use-theme-change'

function Probe({ onChange }: { onChange: () => void }) {
  useOnThemeChange(onChange)
  return null
}

const setTheme = async (value: string): Promise<void> => {
  await act(async () => {
    document.documentElement.setAttribute('data-theme', value)
    await Promise.resolve()
  })
}

afterEach(() => document.documentElement.removeAttribute('data-theme'))

describe('useOnThemeChange (05-B18)', () => {
  it('calls back when the theme attribute changes, and not before', async () => {
    const onChange = vi.fn()
    render(<Probe onChange={onChange} />)
    expect(onChange).not.toHaveBeenCalled()
    await setTheme('light')
    expect(onChange).toHaveBeenCalledTimes(1)
    await setTheme('dark')
    expect(onChange).toHaveBeenCalledTimes(2)
  })

  it('ignores other attributes', async () => {
    const onChange = vi.fn()
    render(<Probe onChange={onChange} />)
    await act(async () => {
      document.documentElement.setAttribute('data-density', 'compact')
      await Promise.resolve()
    })
    expect(onChange).not.toHaveBeenCalled()
    document.documentElement.removeAttribute('data-density')
  })

  it('always calls the newest callback, without watching again', async () => {
    const first = vi.fn()
    const second = vi.fn()
    const view = render(<Probe onChange={first} />)
    view.rerender(<Probe onChange={second} />)
    await setTheme('light')
    expect(first).not.toHaveBeenCalled()
    expect(second).toHaveBeenCalledTimes(1)
  })

  it('stops watching when the component goes', async () => {
    const onChange = vi.fn()
    const view = render(<Probe onChange={onChange} />)
    view.unmount()
    await setTheme('light')
    expect(onChange).not.toHaveBeenCalled()
  })
})
