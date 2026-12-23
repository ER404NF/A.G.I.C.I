# Data source terms

What each source allows, what version 0.1.0 does with it, and what was not checked. Read on
2026-12-23. This is a summary by the people who made the app, not legal advice. Terms change: read
them again before each release.

Rule used: a source whose terms do not clearly allow this app is off.

## On in the installed app

| Source | Needs | What the terms say, in short | What the app does |
|---|---|---|---|
| Tiingo currency prices ([terms](https://app.tiingo.com/tos/), [app developers](https://www.tiingo.com/documentation/appendix/developers), [limits](https://www.tiingo.com/about/pricing)) | Your own free token | An app may use each user's own token if it names Tiingo. The free plan does not allow saving the data or anything worked out from it. Use by outside AI is restricted. Free plan: 50 requests an hour, 1,000 a day | Charts only, held in memory only. See below |
| Federal Reserve news ([terms](https://www.federalreserve.gov/disclaimer.htm)) | Nothing | Public domain; asks to be cited | Stores headline and summary, links to the source |
| European Central Bank news ([terms](https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html)) | Nothing | Free reuse if the source is named; robots file asks for 5 seconds between requests | Stores headline and summary, names the ECB, links to the source |

### Tiingo in detail

- Live quotes, the candles made from them and the recent candles loaded when a chart opens live in
  the app's memory. They are dropped when the live session or the app ends.
- They are not written to the database, price files, raw files or the log, and the answers tell the
  browser not to cache them. Tests check this against a pretend Tiingo.
- Demo wallets, AI traders and the assistant are refused these prices by the server.
- A drawing you make on a currency chart is saved, with the price level you chose.
- The app stops at 45 requests an hour and 900 a day, and waits after Tiingo says the limit is
  reached.
- The chart must show "Data sourced by Tiingo" with a link to https://www.tiingo.com.
- **Not yet tried with a real token.** The forex price service is marked beta by Tiingo, and its
  price page does not list currencies plan by plan.

## Physical exposure (prototype, not in 0.1.0)

Off until the user turns it on. See [ADR-0105](../decisions/ADR-0105-owner-directed-physical-exposure-prototype.md).

| Source | Needs | What the terms say, in short | What the app does |
|---|---|---|---|
| EPA facility list, Envirofacts ([data licence](https://edg.epa.gov/epa_data_license.html)) | Nothing | EPA data is in the public domain by default, with no warranty. See below | Stores whole years, names EPA |
| USGS earthquakes and ShakeMap ([terms](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)) | Nothing | Public domain; asks for the credit "U.S. Geological Survey" | Stores each map version, names USGS |
| National Weather Service alerts ([API page](https://www.weather.gov/documentation/services-web-api), [disclaimer](https://www.weather.gov/disclaimer)) | A program name with each request; contact details are optional and not sent | Open data, free for any purpose. Do not claim it as your own, suggest endorsement, or show changed content as official | Stores the alert area and headline, names NWS, uses no logo |
| National Hurricane Center storms ([GIS page](https://www.nhc.noaa.gov/gis/)) | Nothing | Offered as a convenience and may be late. No separate reuse terms were found; the National Weather Service disclaimer applies to it as part of NWS | Stores the current wind extent. The forecast cone is not read |
| Natural Earth map outlines ([terms](https://www.naturalearthdata.com/about/terms-of-use/)) | Nothing | Public domain | A small cut-out is part of the app |

### EPA in detail

- EPA's data licence page says that all data EPA produces is by default in the public domain, unless
  something else is stated.
- EPA's general disclaimer is narrower for *documents* on its site: free to share for
  "non-commercial, scientific and educational purposes".
- The Envirofacts page states no licence, and the check for one on data.gov gave no clear answer.
- Decision: the facility list is data, so the data licence applies and the use is allowed. Read both
  pages again before this feature is released.

## Off in the installed app

| Source | Why |
|---|---|
| Nasdaq symbol directory ([terms](https://www.nasdaqtrader.com/Trader.aspx?id=CopyDisclaimMain), [files](https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs)) | The site allows one copy for personal, non-commercial use and asks for written consent for anything else, with no exception for the symbol files. The installed app downloads no instrument list; its instruments are the built-in currency pairs |
| SEC EDGAR | Not a problem with its terms: automated clients must give a contact address, and without Nasdaq's list the SEC data would have no company to attach to |
| Coinbase ([market data terms](https://www.coinbase.com/legal/market_data)) | The terms, read only through search excerpts because the page refused automated reading, do not appear to allow an app made for others. Off unless `MARKET_DATA_COINBASE_ENABLED=true` in a developer setup |
| Alpaca ([terms](https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf)) | Its terms ask for 30 days' notice before an app is offered to others, are limited to US residents and forbid passing data on |
| FRED ([API terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html)) | Forbids storing the data and using it for machine learning |
| Bureau of Labor Statistics news ([terms](https://www.bls.gov/developers/termsOfService.htm)) | The content is public domain, but automated readers must give a contact address, which the app does not have |

## Looked at as crypto price sources and not used

| Source | Why |
|---|---|
| Bitstamp ([API page](https://www.bitstamp.net/api/), [terms](https://www.bitstamp.net/legal/terms-of-use/sa/)) | The API page and the terms disagree about commercial use and licensing |
| Kraken ([API guide](https://docs-legacy.kraken.com/api/docs/guides/global-intro/), [terms](https://www.kraken.com/legal/global-terms)) | Use beyond personal use needs Kraken's agreement |

## In the code, not used by the installed app

| Source | Result |
|---|---|
| Frankfurter | Allowed, no key |
| ISO market codes ([terms](https://www.iso20022.org/sites/default/files/2020-02/ISO10383_Terms_of_use.pdf)) | Free to use; republishing all or a large part of the list is not allowed |
| US Treasury Fiscal Data ([licence](https://fiscaldata.treasury.gov/about-us/)) | Free for any use, commercial included |
| ECB exchange-rate data | Same terms as ECB news |
| GDELT ([terms](https://www.gdeltproject.org/about.html)) | Allowed with a citation and a link |
| BEA ([terms](https://www.bea.gov/resources/for-developers)) | Allowed with its required notice |
| home.treasury.gov interest rates | No reuse terms found |
| EIA ([terms](https://www.eia.gov/about/copyrights_reuse.php)) | Public domain, credit with the date. Its API terms page was not read |
| Twelve Data, KAP, MKK, Borsa Istanbul, Yahoo Finance | Switched off in `config/data_sources.yaml`; terms not reviewed for this release |

## Not read

The SEC's own terms were not reviewed for this file.
