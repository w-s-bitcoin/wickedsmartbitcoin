/* A single broad USD snapshot for ordering. Pair charts keep their own quote sources. */
(function () {
  "use strict";
  async function load(signal) {
    const at = Date.now();
    const response = await fetch("https://api.coinbase.com/v2/exchange-rates?currency=USD",
      { cache: "no-store", signal });
    if (!response.ok) return null;
    const { data } = await response.json();
    if (data?.currency !== "USD") return null;
    const usd = {};
    for (const [code, rate] of Object.entries(data.rates || {})) {
      // The informal CUP series and the verified inverse LBP feed use different sources.
      if (!/^[A-Z]{2,6}$/.test(code) || ["CUP", "LBP", "USD"].includes(code)) continue;
      const price = 1 / Number(rate);
      if (Number.isFinite(price) && price > 0) usd[code] = price;
    }
    if (!usd.BTC || !usd.EUR || !usd.JPY || Object.keys(usd).length < 50) return null;
    return { usd, at };
  }

  function project(base, codes, snapshot, selected, quotes, publishedAt, publishedBtc, now = Date.now()) {
    const cutoff = window.WSBUoaLiveQuotes.publishedInstant(publishedAt);
    const fresh = snapshot && snapshot.at > cutoff && snapshot.at <= now;
    const rates = fresh ? { ...snapshot.usd } : {};
    for (const code of selected) {
      const quote = quotes?.[code];
      if (code !== "CUP" && quote?.at > cutoff && quote.at <= now && quote.usd > 0
          && (quote.live || !rates[code] || quote.at > snapshot.at)) rates[code] = quote.usd;
    }
    if (!Object.keys(rates).length) return base;
    const btc = rates.BTC || publishedBtc;
    if (!Number.isFinite(btc) || btc <= 0) return base;
    const values = {};
    for (const code of codes) {
      const usd = code === "USD" ? 1 : rates[code] || base[code] * publishedBtc / 1e8;
      if (Number.isFinite(usd) && usd > 0) values[code] = 1e8 * usd / btc;
    }
    return values;
  }

  window.WSBUoaRanks = { load, project };
})();
