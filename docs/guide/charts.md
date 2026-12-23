# Search and charts

[Guide contents](README.md)

This version has charts for 10 currency pairs: AUD/USD, EUR/GBP, EUR/JPY, EUR/USD, GBP/JPY, GBP/USD, NZD/USD, USD/CAD,
USD/CHF and USD/JPY. There are no stocks, funds or crypto.

The prices come from [Tiingo](https://www.tiingo.com), with [your own free token](keys.md#currency-pairs-tiingo). This
has not been tried with a real token yet.

## Open a chart

Type a pair in the search box at the top, for example `EUR/USD`, and open it. The chart opens with recent candles and
continues live while the market is open. The currency market is closed at the weekend.

How far back the first load goes, if Tiingo has the data:

| Candle | About |
|---|---|
| 1m | 3 days |
| 5m | 21 days |
| 15m | 63 days |
| 30m | 126 days |
| 1h and 4h | 270 days |
| 1D | 5 years |

The 1D candle is not live. It is refreshed at most every 15 minutes.

Tiingo's free plan allows 50 requests an hour and 1,000 a day. The app stops a little earlier, at 45 and 900, and tells
you. Then wait and try again later.

The app does not save Tiingo's prices. They stay in memory until you close the app, and are loaded again next time.
Drawings you make are saved, with the price level you chose.

![The chart page with candles, a moving average and a trend line](../../site/assets/screenshots/chart.png)

*The prices are made-up sample data.*

## Indicators

Add an indicator from the chart's indicator menu. There are 15:

- **Trend:** SMA, EMA, WMA, RMA, DMI/ADX
- **Momentum:** MACD, RSI, Stochastic, Rate of Change
- **Volatility:** ATR, Normalized ATR, Bollinger Bands
- **Volume:** VWAP, VWMA, On-Balance Volume

Click an indicator's settings to change its length and other values. Indicators that need volume are not available for
currency pairs, because that source has no volume.

## Drawings

There are 13 drawing tools: trend line, ray, horizontal ray, horizontal line, vertical line, rectangle, arrow, text,
price range, date range, date and price range, Fibonacci retracement, and trend-based Fibonacci extension. They are
saved on your computer.

## Watchlists

On an instrument's page, save it to a watchlist. **Watchlists** in the top bar opens them at the side. You can group
them in sections, archive them, and export or import them as a file.

## News

The **News** page shows press releases from the US Federal Reserve and the European Central Bank, and Federal Reserve
speeches. The app collects them by itself every 10 to 30 minutes, but only while it is open. This version has no switch
to turn it off. See [privacy](../../PRIVACY.md).

The event calendar, economic figures and company figures exist as pages, but stay empty in this version.

Next: [Wallets](wallets.md)
