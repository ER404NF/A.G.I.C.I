// The one request this app sends from the browser to another server. It is made only when the user
// presses "Check for updates", carries no cookie, no referrer and nothing about the user, and the
// server's Content-Security-Policy allows this address and no other.
export const LATEST_RELEASE_URL = 'https://api.github.com/repos/ER404NF/A.G.I.C.I/releases/latest'

export type UpdateCheck =
  | { kind: 'current' }
  | { kind: 'newer'; version: string }
  | { kind: 'none_published' }
  | { kind: 'unavailable' }

function parts(version: string): number[] | null {
  const match = /^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$/.exec(version.trim())
  return match ? match.slice(1).map(Number) : null
}

/** true when `candidate` is a later x.y.z than `current`; null when either cannot be read. */
export function isNewerVersion(candidate: string, current: string): boolean | null {
  const a = parts(candidate)
  const b = parts(current)
  if (a === null || b === null) return null
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return (a[i] ?? 0) > (b[i] ?? 0)
  }
  return false
}

export async function checkForUpdate(current: string): Promise<UpdateCheck> {
  try {
    const response = await fetch(LATEST_RELEASE_URL, {
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      cache: 'no-store',
      headers: { Accept: 'application/vnd.github+json' },
    })
    if (response.status === 404) return { kind: 'none_published' }
    if (!response.ok) return { kind: 'unavailable' }
    const body = (await response.json()) as { tag_name?: unknown }
    if (typeof body.tag_name !== 'string') return { kind: 'unavailable' }
    const newer = isNewerVersion(body.tag_name, current)
    if (newer === null) return { kind: 'unavailable' }
    return newer
      ? { kind: 'newer', version: body.tag_name.trim().replace(/^v/, '') }
      : { kind: 'current' }
  } catch {
    return { kind: 'unavailable' }
  }
}
