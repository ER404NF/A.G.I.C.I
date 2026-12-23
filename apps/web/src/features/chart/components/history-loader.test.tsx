import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { loadHistory } from '../../../services/market-data.service'
import { HistoryLoader } from './history-loader'

vi.mock('../../../services/market-data.service', () => ({ loadHistory: vi.fn() }))

function press(onLoaded = vi.fn()): () => void {
  render(<HistoryLoader instrumentId="i-1" timeframe="4h" onLoaded={onLoaded} />)
  fireEvent.click(screen.getByRole('button', { name: 'Load history' }))
  return onLoaded
}

describe('HistoryLoader', () => {
  beforeEach(() => vi.mocked(loadHistory).mockReset())

  it('reloads the chart once the history is stored', async () => {
    vi.mocked(loadHistory).mockResolvedValue(null)
    const onLoaded = press()
    await vi.waitFor(() => expect(onLoaded).toHaveBeenCalledOnce())
    expect(vi.mocked(loadHistory).mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 'i-1',
      timeframeSeconds: 14400,
    })
  })

  it('says plainly when the source has no candles of this size', async () => {
    vi.mocked(loadHistory).mockResolvedValue('ProviderError: x: unsupported timeframe 14400s')
    const onLoaded = press()
    expect((await screen.findByRole('status')).textContent).toBe(
      'This source has no 4h history. Try 1h or 1D.',
    )
    expect(onLoaded).not.toHaveBeenCalled()
  })
})
