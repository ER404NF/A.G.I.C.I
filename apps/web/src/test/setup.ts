// M1.26.1: Vitest unit-test setup. Deliberately minimal — no
// @testing-library/jest-dom, since M1.12.3 doesn't name it as a
// required dev dependency and plain DOM assertions are sufficient for
// M1's tests.
import { cleanup } from '@testing-library/react'
import { afterEach, vi } from 'vitest'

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
