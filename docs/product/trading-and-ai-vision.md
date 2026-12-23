# Owner's product vision: trading and AI (captured 2026-12-13)

This records what the owner asked for. It is **not** yet part of the frozen specification (`spec/`), and it does not by
itself change any project rule. Turning it into work needs ADRs and task packets.

## 1. One platform

Everything is done in this app: charts, orders, accounts, AI. No other trading platform's screen is ever used. A
broker's API may be used underneath, unseen.

## 2. Accounts and wallets

* The owner's **ActivTrades** account first; later FTMO and any other account that offers an API.
* **Real wallets:** linked to a trading account; show its actual balance, equity, margin, positions.
* **Virtual wallets:** the user types any amount (100, 1,000, 10,000, 100,000, ...) and may assign it to an AI.

## 3. Trading screen

* Currency pairs (EUR/USD, USD/EUR, USD/JPY, AUD/USD, ...) searched and charted like stocks, with intraday candles.
* Trade from the chart: buy and sell buttons; size by quantity or by money amount.
* Shows which account is used (for example "ActivTrades"), **leverage** and **margin**.
* Order ticket as in normal trading: market, limit, stop, stop-limit; stop loss and take profit.

## 4. Demo trading

The app has its own demo account: live prices, virtual money, nothing sent to a broker.

## 5. AI traders

* Local models through **Ollama**: the user picks a model, the app downloads it, the user picks a strategy, the AI
  trades a virtual wallet on live data. As many AIs as the computer can carry.
* **Playbooks:** detailed strategy documents (day trading, volume, trend, ...) offered in the app; the user can also
  write their own. AIs may also research and propose new strategies, using in-app news and the web.
* AIs keep records of what happened so they can improve.

## 6. Real money

* At the start **only the user** trades real money.
* AI real-money trading is **off by default**. It can be enabled in Settings only after the AI has shown consistent
  results on live data with few losses.
* Risk limits are required (owner: "yes, add risk limits").

## 6b. Setup check and market sections (owner, 2026-12-13)

* On first run, a **setup check** lists each connection one by one: what it unlocks ("US market data", "Forex", later
  others), whether it is set, and a short guide to getting the free key. Forex is an unlock; US and Forex are the
  first two. More markets are added the same way.
* US and Forex are browsed and charted in the normal market section.
* **Turkish markets get their own big section.** There is no free feed, so the user connects their own paid account
  (the owner's father has Matriks) and data comes from it. The tab may show a Matriks or TradingView view.
* Checked 2026-12-13: Matriks sells data APIs (REST, MQTT) to individuals; redistribution is not allowed and Borsa
  Istanbul licence fees apply; sending orders needs a separate Algo licence. Which API the father's current account
  includes is not known. TradingView's embeddable widgets show TradingView data; a user's TradingView account
  cannot be signed in inside another app.

## 7. Facts checked on 2026-12-13

* TradingView reaches brokers because each broker builds a server to TradingView's specification. That link is between
  those two companies; this app cannot use it.
* ActivTrades publishes the NuGet package `ActivTrader.Client.API` (.NET 8, MIT): trading operations and market data
  over WebSockets. It works only for accounts ActivTrades has given the permission; ask their ActivTrader support.
  Not yet established: whether the owner's account is an ActivTrader account, whether the permission is granted,
  whether demo accounts qualify, rate limits, terms.
* This computer: 16 GB RAM, RTX 4060 Laptop (8 GB), Ollama installed.

## 8. Constraints that still apply

`AGENTS.md`: LIVE stays disabled; no broker credentials reach an AI; no direct AI execution authority. An AI order
must pass a deterministic risk check and be placed by the application. Lifting LIVE needs the M16 gate; enabling AI
real-money trading needs an explicit owner decision recorded in an ADR.

## 9. Not yet decided

* The measurable bar for "consistently making money" (for example: minimum period, number of trades, maximum
  drawdown, results after spread and fees).
* Price data before ActivTrades grants API access.
* The order in which this is built against the remaining milestones.
