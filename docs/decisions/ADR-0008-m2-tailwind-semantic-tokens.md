# ADR-0008 --- Tailwind over CSS-variable design tokens

Status: Accepted

Date: 2026-09-21

## Context

M2 needs fast responsive layout work, but later chart/trading milestones must reuse the same semantic colours without being coupled to a palette library.

## Source requirements

`spec/milestones/M02.md` M2.3-M2.5, M2.41-M2.43.

## Decision

CSS custom properties are the design truth (`styles/tokens.css`, `themes.css`; dark default, light supported). Tailwind 4.3 utilities are generated from them through `@theme inline` (`bg-tp-panel`, `text-tp-muted`, ...), so a `data-theme` change recolours everything with no rebuild and JSX never names a palette colour. Contrast is verified by a test that computes WCAG ratios from the real token values.

## Consequences

Adding a colour role means editing `themes.css` and the `@theme inline` map. Bare Tailwind palette classes in JSX are a review smell. No remote fonts/icons; local system fonts only.
