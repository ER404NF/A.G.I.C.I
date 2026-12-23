// M2.7: the only place route path strings are written down. Components use
// `ROUTES` (or `href()` builders) — never a scattered string literal.
export const ROUTES = {
  root: '/',
  login: '/login',
  setup: '/setup', // the first run of the installed app
  app: '/app',
  news: '/app/news',
  watchlists: '/app/watchlists',
  demo: '/app/demo',
  traders: '/app/traders',
  exposure: '/app/exposure',
  agent: '/app/agent',
  settings: '/app/settings',
  settingsAppearance: '/app/settings/appearance',
  settingsDataSources: '/app/settings/data-sources',
  settingsSetup: '/app/settings/setup',
  settingsAbout: '/app/settings/about',
  instrumentPattern: '/app/instrument/:instrumentId',
} as const

export function instrumentPath(instrumentId: string): string {
  return `/app/instrument/${encodeURIComponent(instrumentId)}`
}

// Query-string key carrying the safe internal path to return to after login.
export const RETURN_TO_PARAM = 'returnTo'

// Route-relative segments used inside the `/app` layout route.
export const APP_CHILD = {
  news: 'news',
  watchlists: 'watchlists',
  demo: 'demo',
  traders: 'traders',
  exposure: 'exposure',
  agent: 'agent',
  settings: 'settings',
  settingsAppearance: 'appearance',
  settingsDataSources: 'data-sources',
  settingsSetup: 'setup',
  settingsAbout: 'about',
  instrument: 'instrument/:instrumentId',
} as const

// M2.9 — the only destinations a login may send the browser back to.
// An allowlist of this app's own protected routes, not a blocklist of bad
// inputs: anything that is not exactly one of these is refused.
const SAFE_PATH =
  /^\/app(?:\/(?:news|watchlists|demo|traders|exposure|agent|settings(?:\/(?:appearance|data-sources|setup|about))?|instrument\/[A-Za-z0-9._~%-]+))?\/?(?:[?#][^\s\\]*)?$/

export function isSafeInternalReturnPath(value: string): boolean {
  // Anything that is not a plain rooted path is refused before the
  // allowlist: absolute/protocol-relative URLs, `javascript:` and the
  // backslash form some browsers normalize to `//`. Control characters
  // and whitespace (tab/newline are stripped by URL parsers) too.
  if (typeof value !== 'string' || value.length === 0 || value.length > 2048) return false
  if (!value.startsWith('/') || value.startsWith('//')) return false
  // eslint-disable-next-line no-control-regex
  if (/[\\\x00-\x1f\x7f\s]/.test(value)) return false
  if (!SAFE_PATH.test(value)) return false
  // Belt and braces: it must resolve to the same origin.
  try {
    const base = 'http://return-path.invalid'
    return new URL(value, base).origin === base
  } catch {
    return false
  }
}

// Build the login URL for a protected path, keeping the return path only
// when it is safe (M2.8: "preserve only a safe internal return path").
export function loginPathFor(returnTo: string | null | undefined): string {
  if (returnTo && isSafeInternalReturnPath(returnTo)) {
    return `${ROUTES.login}?${RETURN_TO_PARAM}=${encodeURIComponent(returnTo)}`
  }
  return ROUTES.login
}

// Where to go after a successful login: the requested route when safe,
// otherwise `/app` (M2.1).
export function postLoginDestination(returnTo: string | null | undefined): string {
  return returnTo && isSafeInternalReturnPath(returnTo) ? returnTo : ROUTES.app
}
