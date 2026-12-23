# Changelog

All notable changes to A.G.I.C.I. The newest version is at the top.

## [0.1.0] - Unreleased

The first public version, a beta for 64-bit Windows 10 and 11. **Virtual money only.** It cannot connect to a broker or
place a real order. It is not financial advice.

### What you can do

- Add 15 indicators and use 13 drawing tools.
- Create virtual wallets and set their risk limits.
- Keep watchlists, group them, and export or import them.
- Check your computer for local AI, and download a suggested model through Ollama.
- Read news headlines from the US Federal Reserve and the European Central Bank. They are collected while the app is open.
- Choose the Paper, Dark or Light look.
- Set a new password from the Start menu if you forget it.

### Built, but not yet tried with a real key

- Charts for 10 currency pairs, with recent and live prices from Tiingo and your own free token. The app does not save
  Tiingo's prices.
- The AI research assistant. It needs your own NVIDIA key, and sends your question and the data it uses to NVIDIA.

If you try one of these, please tell us whether it works. Never post your key.

### Known limits

- Virtual wallets cannot trade yet, because no price provider has given us permission to use its prices for that.
- AI traders cannot trade yet. You can set one up, but the part that would make decisions and place virtual orders is not
  built.
- There are no stocks and no crypto.
- The pages for company figures, the event calendar and economic figures stay empty.
- There is no Turkish market data, broker connection or strategy testing.
- The installer is not digitally signed, so Windows shows an "unknown publisher" warning. Computers with Smart App
  Control switched on may block it.

### Security updates

- Updated certifi, Mako and OpenTelemetry for published security advisories (GHSA-6q48-6c7w-9gw2, CVE-2026-102991,
  CVE-2026-126360, GHSA-xcq7-p3pf-p88h).

### Check your download

Compare the SHA-256 code of the installer with `SHA256SUMS.txt`:
<https://er404nf.github.io/A.G.I.C.I/getting-started.html#verify>
