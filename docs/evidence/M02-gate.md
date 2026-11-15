# M2.1 Definition of Done - gate-by-gate status

Source: `spec/milestones/M02.md` M2.1. Legend: **PASS** = verified by a run in this
environment; **PASS\*** = verified with a stated caveat; **MANUAL** = needs a person;
**OPEN** = not done. Environment: Windows 11, Chromium (Playwright), PostgreSQL 18,
real API + worker for the E2E suite. Nothing is committed; CI has not run any of this.

## Product-shell gates

| Gate | Status | Evidence |
|---|---|---|
| `/login` is the only screen with no valid session | PASS | `app-router.test.tsx` (redirects, `/`, unknown URLs), E2E `auth-redirect`, axe/visual login |
| A valid session skips `/login` and enters `/app` | PASS | router test + E2E scenario 3/4 |
| Login redirects to the originally requested route when safe, else `/app` | PASS | `routes.test.ts` (~40 cases), router tests, E2E "returns to the originally requested route" + "unsafe returnTo ignored" |
| Logout invalidates the server session and returns to `/login` | PASS | router sign-out test, E2E 8/9 (row revoked, replayed cookie 401, Back cannot restore) |
| `/app` renders the final shell, not the M1 placeholder | PASS | `app-shell.test.tsx`, `shell.spec.ts` |
| Header, main, right sidebar, AI launcher, News, Profile/Settings implemented | PASS | same |
| Sidebar opens/closes without reloading the route | PASS | unit + E2E (URL unchanged) |
| Desktop sidebar is docked and changes main width | PASS | E2E asserts main width shrinks by > 300 px |
| Compact/mobile sidebar is a modal drawer | PASS | Radix Dialog; unit + E2E at 390 px |
| Exactly one interactive AI launcher in the DOM | PASS | asserted after every transition (unit + E2E) |
| Launcher moves to the sidebar footer when it opens, and back when it closes | PASS | unit + E2E, plus the visual baselines |
| AI panel state is not owned by the launcher | PASS | lives in the shell reducer (reducer test "survives the launcher relocating") |
| Empty-saved-instrument Home | PASS | `app-shell.test.tsx`, visual baselines |
| Fixture/populated Home | PASS* | DEV-only `?fixture=populated`; not reachable in a production build by design |
| Global search shell visible and keyboard accessible | PASS | Ctrl/Cmd+K, compact search surface; real search is M3 (adapter reports "not implemented") |
| News shell without fake news | PASS | test + visual |
| Profile/settings shell | PASS | Radix DropdownMenu; Settings/Appearance/Data sources |
| Capability strip reads from an internal contract | PASS | `GET /api/v1/meta/capabilities` (owner-only, allowlisted, canary test) |
| No vendor labelled "partner" | PASS | text asserted absent on Home/badges |

## Accessibility gates

| Gate | Status | Evidence |
|---|---|---|
| WCAG 2.2 AA target on M2 surfaces | PASS* | axe with `wcag2a/aa, wcag21a/aa, wcag22aa` tags; automated only |
| All functionality usable by keyboard | PASS* | E2E keyboard flows (Ctrl+K, Escape, Tab order in unit tests); full manual pass still MANUAL |
| No non-modal UI traps keyboard focus | PASS | profile menu made `modal={false}` after axe found the aria-hidden defect |
| Mobile drawer traps focus and returns it to the trigger | PASS | E2E asserts focus on the toggle after Escape |
| Contrast 4.5:1 text / 3:1 large + UI | PASS | computed from `themes.css` in both themes (`contrast.test.ts`) |
| Controls at least 40x40 px | PASS | E2E measures every header/main button, link and input in Chromium (inline prose links exempt) |
| Visible focus never hidden by sticky chrome | PASS | structural E2E: `<main>` is the sole scroll owner and starts below the header (nothing scrolls under it); focus inside `<main>` is never above the header while tabbing |
| Login supports autofill; paste never blocked | PASS | `login-form.test.tsx` |
| `prefers-reduced-motion` removes non-essential motion | PASS | E2E emulates reduced motion and asserts every button/link transition duration is ~0 |
| Icon-only buttons have accessible names | PASS | unit tests + axe |
| axe: zero serious/critical on M2 routes | PASS | login (+error state) and every `/app` route x dark/light x 1440/390, plus open overlays |
| Manual keyboard checklist passes | **MANUAL** | checklist in `docs/ui/accessibility.md` |

## Reliability gates

| Gate | Status | Evidence |
|---|---|---|
| Protected routes fail closed if the session cannot be established | PASS | loader + layout tests |
| Transient session-check failure distinct from "not authenticated" | PASS | network failure and 503 both show a retryable state, not `/login` |
| A stale frontend session cannot expose data after backend 401 | PASS | `unauthorizedMiddleware` + cached-session-cleared test |
| Route-level error boundary | PASS | `RouteErrorBoundary` on every route group; no stack/message shown |
| Loading does not jump the layout | PASS | measured 2026-11-03 with the browser's layout-shift entries on the production build, full page load, `e2e/layout-shift.spec.ts`: CLS 0 on `/app`, `/app/news`, `/app/settings`, `/app/settings/data-sources` and the instrument page, desktop and mobile (3 runs). Before two fixes the same test measured 0.203 on News (the Source select grew from 105 to 445 px when its options arrived) and 0.101 on Data sources (a section under a list of unknown length). The 0.1 budget is Core Web Vitals' own boundary, not a spec number. |
| Sidebar/AI state survives route navigation within `/app` | PASS | unit + E2E |
| Back/Forward natural for News/Settings | PASS | E2E goBack/goForward |
| No secrets in frontend code/browser storage | PASS | `no-web-storage.test.ts` (one key, no credential-shaped code, no provider hosts) |
| Theme may be stored locally | PASS | `tp.ui.preferences.v1` only |

## Test gates

| Gate | Status | Evidence |
|---|---|---|
| Reducer/state transition unit tests | PASS | `shell-reducer.test.ts` |
| Component tests: login form, sidebar button, AI relocation, provider badge, route guards | PASS | `login-form.test.tsx`, `shell-parts.test.tsx`, `app-shell.test.tsx`, `app-router.test.tsx` |
| Playwright E2E for authentication/navigation | PASS | 33/33 |
| Playwright screenshot tests at the required viewport matrix | PASS* | 36 baselines (Windows Chromium), opt-in `VISUAL=1`, stable across runs |
| Playwright + axe checks | PASS | see accessibility |
| Fixtures exercise zero- and populated-watchlist layouts | PASS | both, in unit, E2E-adjacent and visual tests |
| Snapshots generated and compared in the same CI environment | **OPEN** | baselines were generated locally; CI needs its own Linux set produced in its pinned image |

## M2.61 accessibility checklist, item by item (CLOSEOUT 02-01)

`e2e/accessibility-checklist.spec.ts` (10 tests) plus the shell and axe specs, run 2026-11-03 against the real
API in Chromium. What a browser cannot decide stays with the owner (OWNER-ACTIONS 6).

| M2.61 item | Status | Evidence |
|---|---|---|
| keyboard-only login | PASS | checklist spec 'keyboard-only login: Tab to each field, type, Enter' |
| keyboard-only primary navigation | PASS | 'keyboard-only primary navigation reaches a route with Enter' |
| open/close watchlist without mouse | PASS | 'the drawer opens from the keyboard, traps Tab and Shift+Tab, and Escape returns focus' (mobile: Enter opens, Escape closes). The docked desktop sidebar is operated by its toggle button, which is a native button; no separate keyboard-only test of the docked state |
| mobile drawer focus trap | PASS | same test: 12 Tab and 12 Shift+Tab presses never leave the dialog |
| Escape closes active modal layer | PASS | shell 'Escape closes the drawer and returns focus to its trigger', 'the AI panel is docked beside the page, truthful, Escape closes it and focus returns' |
| focus returns to opener | PASS | same tests, and the profile-menu test |
| profile menu keyboard navigation | PASS | 'the profile menu is operable by keyboard: Enter opens, arrows move, Escape returns focus' |
| Ctrl/Cmd+K opens/focuses search | PASS | shell 'Ctrl+K focuses the search and the profile menu offers the right items' (Control; the Meta variant is not run on this host) |
| 200% zoom retains core functionality | PASS | '200% zoom keeps the core functions and never scrolls sideways' (640x450 CSS px) and the 400% reflow case (320x256), on `/app`, `/app/news`, `/app/settings` |
| reduced motion removes non-essential motion | PASS | shell 'prefers-reduced-motion removes non-essential motion (M2.44)' |
| visible focus survives high-contrast settings | PASS | 'visible focus survives forced colours (Windows high contrast)': Chromium's forced-colors emulation, every focused control on `/login` keeps a non-zero outline (break-checked: removing the outline fails it) |
| icon-only buttons have spoken names | PASS* | 'every button and link on the main routes has a spoken name': no nameless button/link/menuitem/tab/checkbox/combobox/textbox in the accessibility tree of four routes (break-checked: removing the profile button's `aria-label` fails it). What the screen reader SAYS: OWNER |
| no information conveyed only by color | PASS* | axe `link-in-text-block` and `color-contrast` on three routes ('colour is not the only carrier'); statuses are words, tested in unit tests. A person judging every state without colour: OWNER |
| password paste works | PASS | 'the sign-in page names its password input for password managers and lets a paste through' (a cancelable paste event is not cancelled; `autocomplete=current-password`) |

## Not verified here

* What a screen reader actually says, and a person's judgement of colour-only states (OWNER-ACTIONS 6).
* Anything in CI, Docker, Firefox/WebKit (CLOSEOUT 05-04 runs the chart's critical tests there), and Linux visual baselines (OWNER-ACTIONS 7).
* A real HTTPS production browser session: the production cookie variant was run over plain http on localhost (M01-gate), which Chromium treats as a secure origin.
