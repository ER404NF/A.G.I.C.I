import type { JSX } from 'react'
import { useSystemInfo } from '../../services/system.service'
import { SelfTestJobPanel } from './SelfTestJobPanel'
import { SystemSocketPanel } from './SystemSocketPanel'

// M1.12.7's `SystemDiagnosticsPage` — "development only." Genuinely
// functional: calls the real `GET /api/v1/system/info` endpoint
// through the typed client + generated schema.
export function SystemDiagnosticsPage(): JSX.Element {
  const { data, isLoading, error } = useSystemInfo()

  return (
    <main>
      <h1>System diagnostics</h1>
      {isLoading && <p>Loading…</p>}
      {error != null && <p role="alert">Failed to load system info.</p>}
      {data != null && <pre>{JSON.stringify(data, null, 2)}</pre>}
      <SystemSocketPanel />
      <SelfTestJobPanel />
    </main>
  )
}
