# A.G.I.C.I.

Charts and virtual wallets on your own Windows computer. Free and open source.

[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache_2.0-14110f)](LICENSE)

**[Download the beta for Windows](https://github.com/ER404NF/A.G.I.C.I/releases/latest)** ·
[Website](https://er404nf.github.io/A.G.I.C.I/) · [User guide](docs/guide/README.md) ·
[Questions](https://er404nf.github.io/A.G.I.C.I/faq.html)

![The chart page with candles, a moving average and a trend line. Made-up sample data.](site/assets/screenshots/chart.png)

*Real screen of the app. The prices are made-up sample data.*

A.G.I.C.I. has currency charts with indicators and drawing tools, virtual wallets, news headlines and a setup
check for local AI. There is no account with us, no server of ours and no tracking.

> **This is a beta with virtual money only.** It cannot place real orders. It is not financial advice.
> Please read the [disclaimer](DISCLAIMER.md).

## What is in it

- Charts for 10 currency pairs, with recent and live prices from Tiingo. You need your own free Tiingo token
- 15 indicators and 13 drawing tools
- Virtual wallets with risk limits you set yourself
- Watchlists you can group, export and import
- News headlines from the US Federal Reserve and the European Central Bank, collected while the app is open
- A computer check that suggests a local AI model and downloads it through [Ollama](https://ollama.com). Nothing in this
  version uses the model yet

## What does not work yet

- **Virtual wallets cannot trade yet**, because no price provider has given us permission to use its prices for that. You
  can make a wallet and set its limits.
- **AI traders cannot trade yet.** You can set one up, but the part that would make decisions and place virtual orders is
  not built.
- There are no stocks and no crypto.
- The currency charts have not been tried with a real Tiingo token yet. The app does not save Tiingo's prices, so charts
  need the internet.
- The AI research assistant needs your own NVIDIA key, and has not been tried with a real one. It sends your question and
  the data it uses to NVIDIA.
- The pages for company figures, the event calendar and economic figures exist, but stay empty.
- There is no real-money trading, broker connection, strategy testing or Turkish market data.

## Quick start

1. Download `AGICI-Setup-0.1.0.exe` from the
   [latest release](https://github.com/ER404NF/A.G.I.C.I/releases/latest). You need 64-bit Windows 10 (version 1809 or
   newer) or Windows 11.
2. The file is not digitally signed yet, so Windows warns about an "unknown publisher".
   [Check the file first](docs/guide/install.md#check-the-file), then run it.
3. Open **A.G.I.C.I.** from the Start menu and create your sign-in. It exists only on your computer.
4. Add your free [Tiingo token](docs/guide/keys.md#currency-pairs-tiingo), or press **Skip for now**.
5. Press **Open EUR/USD**.

The [user guide](docs/guide/README.md) explains the rest.

## Privacy

The app has no telemetry. It contacts two public news services by itself, and others only if you add their key or
ask for it. [PRIVACY.md](PRIVACY.md) lists every one and what it is sent.

## Help and feedback

- Something broke or is unclear: [open an issue](https://github.com/ER404NF/A.G.I.C.I/issues). Never post a key or
  password.
- A security hole: please [report it privately](SECURITY.md).
- You want to change the code: see [CONTRIBUTING.md](CONTRIBUTING.md) for the developer setup.
- What changed: [CHANGELOG.md](CHANGELOG.md). Detailed build status: [docs/PROGRESS.md](docs/PROGRESS.md).

## Licence and credits

Made by **ER404NF** and **violettflynn**.

The code is under the [Apache License 2.0](LICENSE). The name and logo are covered by the
[trademark policy](TRADEMARK.md). Charts use the open source
[Lightweight Charts](https://github.com/tradingview/lightweight-charts) library by
[TradingView, Inc.](https://www.tradingview.com/) Other notices are in [NOTICE](NOTICE). A.G.I.C.I. is independent and
is not connected to or endorsed by any company named here.
