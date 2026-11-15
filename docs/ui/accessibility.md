# Accessibility

Target: WCAG 2.2 AA on M2 surfaces.

## Automated (in CI/local)

* `e2e/accessibility.spec.ts`: axe (`wcag2a/aa`, `wcag21a/aa`, `wcag22aa`) on login,
  every `/app` route, in dark and light, at 1440 px and 390 px, plus open overlays
  (docked sidebar, profile menu, AI dialog, mobile drawer, compact search). Zero
  serious/critical violations required. It found one real defect (modal profile menu
  hid `#root`), fixed in ADR-0009.
* `styles/contrast.test.ts`: WCAG contrast computed from `themes.css` - text >= 4.5:1,
  UI borders and focus ring >= 3:1, both themes (found two sub-3:1 border tokens).
* Vitest: labels, roles, landmarks, tab order, focus return, one launcher, one `<main>`.

## Conventions

Landmarks: `header`, `nav aria-label="Primary"`, one `main#main-content`, `aside
aria-label="Watchlists"`, `nav aria-label="Settings"`. Skip link first. Icon-only
buttons have `aria-label`s; decorative icons are `aria-hidden`. Visible text is never
replaced by a differently-worded accessible name. Focus ring 2 px, `scroll-padding-top`
keeps focus clear of the sticky header. Product hit-target floor 40 px (AI launcher
52-56 px). `prefers-reduced-motion` removes non-essential motion. Login: native form,
autofill attributes, paste allowed, no CAPTCHA, errors as text in `role="alert"`.

## Manual checklist (M2.61) - to be run by a person

Automated tests do not replace this. Tick each with date/initials when done:

```text
[ ] keyboard-only login
[ ] keyboard-only primary navigation
[ ] open/close watchlist without mouse
[ ] mobile drawer focus trap
[ ] Escape closes active modal layer
[ ] focus returns to opener
[ ] profile menu keyboard navigation
[ ] Ctrl/Cmd+K opens/focuses search
[ ] 200% zoom retains core functionality
[ ] reduced motion removes non-essential motion
[ ] visible focus survives high-contrast settings
[ ] icon-only buttons have spoken names (screen reader)
[ ] no information conveyed only by color
[ ] password paste works
```
