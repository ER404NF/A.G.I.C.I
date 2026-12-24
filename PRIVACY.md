# Privacy

Applies to A.G.I.C.I. 0.1.0 for Windows.

**We collect nothing.** The app has no telemetry, no analytics, no advertising and no account with us. We run no server.

## What stays on your computer

Your sign-in, wallets, chart settings, drawings, watchlists, notes, conversations, collected news, keys and logs.
Also the holdings, owner matches and public records of the Exposure page (see below).
They are in the folder `%LOCALAPPDATA%\AGICI`. Anyone who can use your Windows account can read that folder. Your keys
are in the file `settings.env` there. Only your Windows user can read it, but it is **not encrypted**.

The app does not save Tiingo's prices. They stay in memory until the app stops. A drawing you make on a chart is saved,
with the price level you chose.

## Services the app contacts

Each service also sees your internet address, as every website does, and has its own privacy policy.

| Service | Address | When | What is sent |
|---|---|---|---|
| US Federal Reserve | `www.federalreserve.gov` | By itself while the app is open, every 10 to 30 minutes, for news | A plain request with the program name `agici-research/0.1` |
| European Central Bank | `www.ecb.europa.eu` | By itself while the app is open, every 10 to 30 minutes, for news | A plain request with the program name `agici-research/0.1` |
| Tiingo | `api.tiingo.com` | Only with your Tiingo token: you open a currency chart, and while it is live | Your token, the pair names and the dates and candle size you look at |
| NVIDIA | `integrate.api.nvidia.com` | Only with your NVIDIA key: you ask the research assistant something | Your key, your question, earlier messages in that conversation, and the app data used to answer, such as headlines. Tiingo's prices, and drawings on currency charts, are not sent |
| GitHub | `api.github.com` | You press **Check for updates**. Never by itself | A plain request for the newest version number |
| Ollama | `127.0.0.1` (your own computer) | You open Setup, or press Download on a model | The model name. The Ollama program then downloads the model from its own servers |

### Physical exposure (not in version 0.1.0)

The Exposure page is **off until you turn it on**. While it is on and the app is open, it contacts four US government
services with the program name `agici-research/0.1` and nothing else about you:

| Service | Address | When | What is asked for |
|---|---|---|---|
| Environmental Protection Agency | `data.epa.gov` | Once a week, and when you ask for another year | The whole list of US facilities for a year |
| Geological Survey | `earthquake.usgs.gov` | Every 10 minutes, and when you ask for a past earthquake | The public list of earthquakes, and every shaking map in and around the United States above a fixed strength |
| National Weather Service | `api.weather.gov` | Every 10 minutes | All current severe and extreme alerts |
| National Hurricane Center | `www.nhc.noaa.gov` | Every 30 minutes | All current storms |

Your holdings and matches are never sent. The requests are the same whether you have holdings or not, and an automatic
test checks this. If you type the ID of a past earthquake, the Geological Survey sees which one you asked for. The map
is stored in the app, so no map service sees where you look. The research assistant cannot see your holdings. The
reports you save do name them.

NVIDIA's free service is a trial with its own terms. We could not confirm how long NVIDIA keeps what you send or how it
may use it, so do not type anything private into the assistant.

If you click a link to another website, it opens in your browser and that site sees your visit.

### Only if you type commands

The source code also has commands for developers that collect news from `www.bls.gov` and search GDELT
(`api.gdeltproject.org`). They send plain requests or the search words. The app does not run them by itself. The
repository also contains code for other providers, such as Alpaca,
Coinbase, the SEC and Nasdaq. The installed app does not use it.

## Your choices

- Do not add a key, and that service is not used.
- News is collected only while the app is open. This version has no switch to turn it off.
- Leave the Exposure page off, or turn it off there at any time. What it saved stays on your computer.
- Remove a key in Setup at any time. You can also cancel it on the provider's website.
- Delete everything by uninstalling and choosing to delete your data. See the
  [guide](docs/guide/backup-update-remove.md).

## The website and downloads

<https://er404nf.github.io/A.G.I.C.I/> sets no cookies and has no trackers, outside fonts or scripts. GitHub hosts the
website, the downloads and the issue pages, and has its own
[privacy statement](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).

## Changes and questions

Changes to this page are visible in its GitHub history. For questions,
[open an issue](https://github.com/ER404NF/A.G.I.C.I/issues), without private details.
