/* Apply the newest accepted BTC/USD quote without changing published history. */
(function () {
  "use strict";

  const DAY_MS = 86400000;

  function observeHigh(previous, quote) {
    if (!(quote?.price > 0) || !Number.isFinite(Number(quote.at))) return previous;
    const day = new Date(Number(quote.at)).toISOString().slice(0, 10);
    if (previous?.day > day) return previous;
    const candle = quote.candle || (previous?.day === day && previous.candle);
    return { day, ...(candle ? { candle } : {}), price: previous?.day === day
      ? Math.max(previous.price, quote.price) : quote.price };
  }

  // Both sources use UTC day buckets. A rolling 24-hour high can include yesterday.
  async function fetchHigh(signal) {
    const start = Math.floor(Date.now() / DAY_MS) * 86400;
    const sources = [
      ["Coinbase", "https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400"],
      ["Kraken", "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=1440&since=" + start],
    ];
    for (const [source, url] of sources) {
      try {
        const request = AbortSignal.any ? AbortSignal.any([signal, AbortSignal.timeout(7500)]) : signal;
        const response = await fetch(url, { signal: request, cache: "no-store" });
        if (!response.ok) continue;
        const data = await response.json();
        const rows = source === "Coinbase" ? data : data.result?.XXBTZUSD;
        const candle = rows?.find(row => row[0] === start);
        if (!candle || Math.floor(Date.now() / DAY_MS) * 86400 !== start) continue;
        const [, first, high, third, close] = candle.slice(0, 5).map(Number);
        const [low, open] = source === "Coinbase" ? [first, third] : [third, first];
        if ([low, high, open, close].every(x => Number.isFinite(x) && x > 0)
            && low <= Math.min(open, close) && high >= Math.max(open, close)) {
          return { price: high, at: start * 1000, candle: source };
        }
      } catch (_) {
        if (signal.aborted) return null;
      }
    }
    return null;
  }

  function withQuote(rows, quote, now = Date.now(), observedHigh = null) {
    if (!Array.isArray(rows) || !rows.length) return rows;
    const latest = rows.at(-1);
    const hasSpot = quote?.price > 0;
    if (!hasSpot && (observedHigh?.day !== latest.date || !(observedHigh.price > latest.price))) return rows;
    const spot = hasSpot ? quote.price : latest.price;
    const quoteAt = hasSpot ? Number(quote.at) : Date.parse(latest.date);
    if (!Number.isFinite(quoteAt) || quoteAt > now + 90000) return rows;
    const today = new Date(quoteAt).toISOString().slice(0, 10);

    const latestMs = Date.parse(`${latest.date}T00:00:00Z`);
    const todayMs = Date.parse(`${today}T00:00:00Z`);
    const gapDays = Math.round((todayMs - latestMs) / DAY_MS);
    if (gapDays < 0) return rows;

    const previousAth = gapDays === 0 ? rows[rows.length - 2]?.athPrice : latest.athPrice;
    const previousHigh = Number.isFinite(previousAth) ? previousAth : 0;
    const observedPrice = observedHigh?.day === today ? Number(observedHigh.price) : spot;
    const high = gapDays === 0 ? Math.max(latest.price, spot, observedPrice)
      : Math.max(spot, observedPrice);
    const athPrice = Math.max(previousHigh, gapDays === 0 ? latest.athPrice : 0, high);
    const athDate = high >= athPrice ? today : latest.athDate;
    const liveRow = {
      ...(gapDays === 0 ? latest : {}),
      date: today,
      timestamp: hasSpot ? new Date(quoteAt).toISOString() : latest.timestamp,
      height: gapDays === 0 ? latest.height : null,
      price: high,
      snapshotPrice: gapDays === 0 ? latest.snapshotPrice : spot,
      ...(hasSpot ? { spotPrice: spot } : {}),
      athPrice,
      athDate,
      isAth: high > previousHigh,
      daysSinceAth: Math.round((todayMs - Date.parse(`${athDate}T00:00:00Z`)) / DAY_MS),
    };
    return gapDays === 0 ? [...rows.slice(0, -1), liveRow] : [...rows, liveRow];
  }

  // A quote can add a provisional UTC day before its first published row.
  // Give only the endpoint the latest known height, even without a quote.
  function withBlock(priced, published, blocks) {
    const latest = published.at(-1);
    if (!latest) return priced;
    const tip = blocks?.current(latest.height, priced.at(-2)?.height);
    if (!tip && priced.at(-1).height != null) return priced;
    const rows = priced.slice();
    rows[rows.length - 1] = { ...priced.at(-1), height: tip?.height ?? latest.height,
      blockSource: tip?.source, minedAt: tip?.minedAt };
    return rows;
  }

  window.WSBAthLivePrice = Object.freeze({ fetchHigh, observeHigh, withQuote, withBlock });
}());
