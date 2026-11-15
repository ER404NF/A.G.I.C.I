# Design tokens

Files: `apps/web/src/styles/{tokens,themes,accessibility,utilities,index}.css`.

* `tokens.css`: sizes, spacing, radii, control heights, motion, fonts (local system
  fonts only), header 56/52 px, sidebar 336 px.
* `themes.css`: semantic colour roles per theme (`--color-app-bg`, `panel-bg`,
  `surface`, `surface-elevated`, `border`, `border-strong`, `text`, `text-secondary`,
  `text-muted`, `accent`, `accent-hover`, `on-accent`, `positive`, `negative`,
  `warning`, `danger`, `focus-ring`, `scrim`). Dark default; `data-theme="light"`.
* `index.css`: `@theme inline` maps roles to Tailwind (`bg-tp-*`, `text-tp-*`).
* z-index scale: `lib/z-index.ts` (`Z`), no ad-hoc values.
* Theme/density preference: `lib/ui-preferences.ts` (`tp.ui.preferences.v1`, the only
  storage key), applied to `<html>` before first paint in `main.tsx`.

Rules: never encode meaning with a palette colour in JSX; status/positive/negative is
never conveyed by colour alone; a colour change must keep `styles/contrast.test.ts`
green.
