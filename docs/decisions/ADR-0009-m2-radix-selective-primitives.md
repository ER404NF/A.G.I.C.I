# ADR-0009 --- Radix used selectively

Status: Accepted

Date: 2026-09-21

## Context

Dialogs, drawers and menus are easy to get wrong (focus trap, focus return, Escape ownership, aria-hidden handling). Everything else is simpler as native HTML.

## Source requirements

`spec/milestones/M02.md` M2.29, M2.33, M2.35, M2.69, M2.87.

## Decision

Use the `radix-ui` package only for Dialog (AI dialog, mobile watchlist drawer, compact search) and DropdownMenu (profile menu). Everything else is native: form controls, the docked sidebar `<aside>`, settings `<nav>` links, disclosure. The profile menu is `modal={false}`: in modal mode Radix sets `aria-hidden` on `#root` while it still contains focusable elements, which axe reports as a serious violation (found by the M2 axe scan) and which conflicts with the no-keyboard-trap gate for a non-modal menu.

## Consequences

The topmost primitive owns dismissal; there is no global Escape handler. Radix Themes is not used. New primitives need a justification here.
