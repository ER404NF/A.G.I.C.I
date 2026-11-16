// M1.26.1: Vitest unit-test setup. Deliberately minimal — no
// @testing-library/jest-dom, since M1.12.3 doesn't name it as a
// required dev dependency and plain DOM assertions are sufficient for
// M1's tests.
import { cleanup, configure } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

// Timing budgets are not assertions. Testing Library waits at most 1000 ms for a `findBy*` / `waitFor`
// by default; on a machine that is busy (a type-check running beside the suite, 16 busy cores in the
// loaded-run experiment of 2026-11-05) a lazy route or a mocked fetch simply takes longer, and 14 tests
// in 8 files failed for that reason alone. A wait still ends the moment its condition holds, so a healthy
// run is not slower; only a test that really is broken waits longer before it fails. The test timeout
// in vitest.config.ts is raised for the same reason.
configure({ asyncUtilTimeout: 10_000 })

afterEach(() => {
  cleanup()
})

// `api/client.ts`'s `api` singleton (openapi-fetch) captures
// `globalThis.fetch` once, at `createClient()` call time — the first
// time any test file imports `client.ts`, which happens before that
// test's own `beforeEach`/`it()` body runs. A per-test
// `vi.stubGlobal('fetch', ...)` is too late to be seen by an
// already-constructed client (found by actually running a test this
// way and watching it attempt a real network connection instead of
// hitting the mock). Stubbing here in `setupFiles` — which Vitest
// runs before any test file's own imports are resolved — installs
// the mock *before* `client.ts` can ever capture the real `fetch`.
// Tests that need a specific response call
// `fetchMock.mockResolvedValueOnce(...)`/`mockResolvedValue(...)` on
// this same shared instance; `afterEach` resets it so tests don't leak
// into each other.
export const fetchMock = vi.fn()
vi.stubGlobal('fetch', fetchMock)

// jsdom ships a real `WebSocket` that would try to reach a server that is not there, so every
// component that opens the tab's system socket (the app shell does) would start dialling and
// retrying. An inert one stands in by default; a test that needs to see or drive the socket
// stubs its own `WebSocket`, as `system-socket.test.ts` and the live-event tests do.
class InertWebSocket {
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onmessage: ((event: MessageEvent<string>) => void) | null = null
  readonly url: string
  constructor(url: string) {
    this.url = url
  }
  close(): void {}
}
vi.stubGlobal('WebSocket', InertWebSocket)

afterEach(() => {
  fetchMock.mockReset()
})
