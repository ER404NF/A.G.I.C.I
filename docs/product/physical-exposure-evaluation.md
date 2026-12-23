# Private physical exposure: evaluation (2026-12-23)

Not part of the frozen specification. The owner asked for a niche feature that large firms need, with Osiris as a
starting point, and for a separate chat to build it.

## The idea

A disaster happens. The app answers, for the user's own list of holdings:

1. **Which sites were hit, and how hard?** Measured shaking or an official warning area at each site, not a pin on a map.
2. **Who owns them?** The owners and their percentages, matched to the user's holdings.
3. **What was known at the time?** The view can be rolled back to a past moment and says which data version it used.
4. **Can I show my work?** An exposure report with every source, time, data version and unanswered question.

The holdings never leave the computer, and neither does anything that would reveal them.

## Why this one

| Idea | Need at large firms | Different? | Free data we may use | Fits the app | Verdict |
|---|---|---|---|---|---|
| **Private physical exposure with history** | High | Strong as a combination | Yes, US first | Strong: events, history, evidence exist | **Build** |
| Live world map like Osiris | Medium | No: Osiris and World Monitor are free | Mixed | Weak | Only as the display |
| Shipping chokepoint monitor | High | No: Bloomberg, World Monitor | IMF asks for permission for commercial reuse and bulk automated download | Medium | Later, with permission |
| Worldwide energy-asset ownership | High | Medium | Global Energy Monitor, open licence reported | Good | Later stage of this |
| Satellite activity at sites | High | No: specialist vendors | Heavy processing | Weak | No |

## What exists already

- **Osiris** (`simplifaisoul/osiris`, MIT, about 12,600 stars): flights, cameras, quakes, fires, news, markets on a
  map. Its README describes no link from an event to the facilities and owners behind a user's holdings.
- **World Monitor** (`koala73/worldmonitor`, AGPL-3.0, about 96,000 stars): the stronger free rival, with a finance
  edition, desktop app and local AI. A brief code search found no company-exposure feature; that is not proof.
- **Bloomberg**: maps of energy assets, ships and ports, facility locations over hazard maps, supplier relationships.
- **MSCI** (over 4 million facilities) and **S&P** (over 7 million asset locations): far wider coverage, sold to
  institutions. **Interos** and **Z2Data** sell supplier disaster alerts.

**Honest claim:** no product was found that combines free, runs locally, keeps holdings private, uses event footprints,
and can be rolled back with evidence. Each part exists somewhere. Do not advertise "nothing like it exists", "replaces
Bloomberg", or worldwide coverage.

## Tested on real data

EPA facilities (owner percentages, coordinates) against the USGS shaking grid:

| Earthquake | EPA year used | Facilities in the mapped area | Shaking 4+ | Shaking 5+ | Hardest-hit example |
|---|---|---|---|---|---|
| M7.1 Ridgecrest, July 2019 | 2017 | 646 | 126 | 7 | Searles Valley Minerals, 7.2 |
| M5.4 Coalson Draw, Texas, November 2022 | 2021 | 307 | 50 | 2 | Delaware Compressor Station (Regency Energy Partners), 6.0 |

About 99.7% of rows named an owner and all had coordinates (10,119 and 10,958 rows). No key was needed.

What the test also showed:

- **Owner names are the hard part.** The Texas result lists "APACHE CORP" and "APA CORP" separately. Old names and
  subsidiaries stay in the data. A person must confirm each match.
- **It is a reconstruction, not true history.** Both agencies serve today's version of old records. True "known at the
  time" starts when the app begins saving its own copies.
- **Landfills and county sites** are in the data and must be filterable.

## Data sources

| Source | Gives | Terms as read 2026-12-23 | Decision |
|---|---|---|---|
| USGS earthquakes and ShakeMap | Events, shaking grid | Public domain, credit asked | Use |
| NWS alerts API | Official warning areas | Free for any purpose; app name in User-Agent, contact optional | Use |
| National Hurricane Center | Storm positions, forecast | NWS disclaimer: public domain unless noted | Use; formats not checked |
| EPA Envirofacts `PUB_DIM_FACILITY` | US facility, coordinates, owners, share, year | **Terms not read** | Confirm terms first |
| Natural Earth | Base map | Public domain | Bundle in the app |
| Global Energy Monitor | Worldwide energy assets, owners, LEI | CC BY 4.0 per search result; download page does not state it; may need a form | Later, user imports the file |
| GDACS | Worldwide alerts | No reuse grant found | Do not use |
| IMF PortWatch | Chokepoint traffic | See above | Do not use without permission |

EPA covers only facilities in its greenhouse gas reporting programme: large industrial and energy sites, not offices,
shops or most factories. EPA has proposed cutting the programme back; the outcome was not confirmed. The app must show
the data year and must never read "no known site" as "not exposed".

## Limits

- US only at first. No revenue or money at risk: the data does not support it.
- Being inside a shaken area is not proof of damage.
- The installed app has no stock prices, so a price reaction cannot be shown for companies yet.
- Whether firms would adopt it is untested. Talk to a few analysts or risk managers before adding more regions.

## Links

[Osiris](https://github.com/simplifaisoul/osiris) ·
[World Monitor](https://github.com/koala73/worldmonitor) ·
[Bloomberg BMAP, Cambridge library](https://infolib.blog.jbs.cam.ac.uk/?p=9721) ·
[Bloomberg geolocation risk](https://www.bloomberg.com/professional/?p=84044) ·
[MSCI guide](https://www.msci.com/downloads/web/msci-com/research-and-insights/paper/physical-risk-guide-for-asset-owners-and-asset-managers/MSCI%20Physical%20Risk%20Guide%20for%20AO%20and%20AM.pdf) ·
[S&P physical risk](https://www.marketplace.spglobal.com/en/datasets/physical-risk-(148)) ·
[USGS terms](https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits) ·
[NWS API](https://www.weather.gov/documentation/services-web-api) ·
[NWS disclaimer](https://www.weather.gov/disclaimer) ·
[EPA data sets](https://www.epa.gov/ghgreporting/data-sets) ·
[EPA February 2026 rule](https://www.govinfo.gov/content/pkg/FR-2026-02-27/pdf/2026-03995.pdf) ·
[Natural Earth terms](https://www.naturalearthdata.com/about/terms-of-use/) ·
[Global Energy Monitor](https://globalenergymonitor.org/projects/global-energy-ownership-tracker/download-data/) ·
[GDACS terms](https://www.gdacs.org/About/termofuse.aspx) ·
[IMF terms](https://www.imf.org/en/About/copyright-and-terms)
