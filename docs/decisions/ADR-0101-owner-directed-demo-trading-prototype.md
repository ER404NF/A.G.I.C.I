# ADR-0101 --- Owner-directed demo (PAPER) trading prototype, ahead of the M14 and M15 gates

Status: Accepted. The owner asked for it on 2026-12-13 (`docs/product/trading-and-ai-vision.md`).

## Context

The owner wants a demo account inside the platform: virtual money, live prices, an order ticket with leverage,
margin, stop loss and order types. This is part of M14 (risk) and M15 (paper trading). Their gates are not met and
M11-M13 do not exist; `spec/CODING_ORDER.md` allows a prototype when upstream contracts are mocked explicitly.

## Decision

1. Build a **PAPER-only** slice in `trading_platform/execution/`. It is a prototype: it closes no M14 or M15 row.
2. The only environment is `PAPER`. There is no live adapter, no broker credential and no live endpoint. `LIVE` is
   not a value the code accepts.
3. **Manual orders only** (M14.63 `RISK_ENFORCED`): every order passes a deterministic risk check before it is
   accepted. No override. No AI places orders in this slice.
4. **No invented risk numbers** (M14.6): a virtual wallet cannot trade until its owner has set its leverage, largest
   order value and daily loss limit. A kill switch blocks new risk; closing stays possible (M14.38).
5. **Fills are simulated from real quotes**: a market buy fills at the ask and a sell at the bid, only while the
   quote is fresh. Without a fresh quote the order is rejected, never filled from a stale or invented price. The
   screen says these are simulated fills (M15.23).
6. Orders have an append-only event history and fills are separate rows (M15.7, M15.8). A client order id makes a
   repeated request one order (M15.9).
7. Money is `Decimal`. A wallet is in USD; only instruments priced in USD can be traded until a currency conversion
   source exists (M14.82).

## Not in this slice

Partial fills, replace, time in force other than good-till-cancelled, swap/overnight charges, commissions (zero and
labelled so), liquidation by margin call, reconciliation with a broker, shadow mode, forward-run reports.

## Revisit trigger

ActivTrades grants API access (a real adapter, read-only first), or AI traders are to place demo orders.
