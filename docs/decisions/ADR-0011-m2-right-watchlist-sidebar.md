# ADR-0011 --- Right-hand docked watchlist sidebar

Status: Accepted

Date: 2026-09-21

## Context

Saved instruments need a persistent home that does not fight the main workspace, and the layout must work from phones to wide desktops.

## Source requirements

`spec/milestones/M02.md` M2.14, M2.27-M2.29, M2.38, M2.78.

## Decision

A right sidebar, 336 px (range 300-380), docked at >= 1180 px (a plain `<aside aria-label="Watchlists">`, not a dialog, shrinking the main region) and a modal Radix drawer below that. Not user-resizable in M2. Grid rows `auto minmax(0,1fr) auto` keep the AI footer from overlapping focused rows. Content is fixture identity metadata only; when nothing is saved it says so.

## Consequences

Breakpoints are project decisions (1180 docked, 900 full search). The sidebar content is replaced by real watchlists in M3.
