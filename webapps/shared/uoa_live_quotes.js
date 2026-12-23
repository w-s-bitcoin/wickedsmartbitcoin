/* Selected USD quotes for Unit of Account and Bitcoin Net Worth. Published rows stay immutable. */
(function () {
  "use strict";

  const POLL_MS = 60000;
  const FRESH_MS = 60000;
  const TIMEOUT_MS = 12000;
  const METALS = new Set(["XAU", "XAG", "XPT", "XPD"]);
  // CUP history uses the informal-market rate; indicative FX quotes use a different market.
  const SNAPSHOT_ONLY = new Set(["CUP"]);
  // LBPUSD is inconsistent with USDLBP (0.000007 vs 89500 on 2026-10-29).
  // Use the verified USD-denominated direction; never fall back to that bad leg.
  const INVERSE_ONLY = new Set(["LBP"]);
  const dayOf = (instant) => new Date(instant).toISOString().slice(0, 10);

  function publishedInstant(value) {
    const text = String(value || "").trim().replace(" UTC", "Z").replace(" ", "T");
    const parsed = Date.parse(text);
    return Number.isFinite(parsed) ? parsed : 0;
  }

  function project(rows, selected, quotes, snapshotUsd, publishedAt, now = Date.now()) {
    if (!Array.isArray(rows) || !rows.length) return { rows, used: {}, provisional: false };
    const latest = rows[rows.length - 1];
    const latestDay = dayOf(latest.date);
    const today = dayOf(now);
    if (latestDay > today) return { rows, used: {}, provisional: false };
    const cutoff = Math.max(publishedInstant(publishedAt), Number(latest.date));
    const used = {};
    const values = {};
    for (const code of new Set(selected)) {
      const snapshot = code === "USD" ? 1 : Number(snapshotUsd?.[code]);
      const quote = quotes?.[code];
      const accepted = !SNAPSHOT_ONLY.has(code) && quote && Number.isFinite(Number(quote.usd))
        && Number(quote.usd) > 0 && Number.isFinite(quote.at)
        && quote.at > cutoff && quote.at <= now && dayOf(quote.at) >= latestDay;
      const usd = accepted ? Number(quote.usd) : snapshot;
      if (Number.isFinite(usd) && usd > 0) values[code] = usd;
      if (accepted) used[code] = quote;
    }
    if (!Object.keys(used).length || selected.some((code) => !(values[code] > 0))) {
      return { rows, used: {}, provisional: false };
    }
    const targetDay = Object.values(used).map((quote) => dayOf(quote.at)).sort().at(-1);
    const provisional = targetDay > latestDay;
    const projected = {
      ...latest,
      date: provisional ? new Date(`${targetDay}T00:00:00Z`) : latest.date,
      price: values.BTC || latest.price,
      liveUsdValues: values,
      provisional,
    };
    return {
      rows: provisional ? [...rows, projected] : [...rows.slice(0, -1), projected],
      used,
      provisional,
    };
  }

  function create({ onQuote, isCrypto = () => false } = {}) {
    const quotes = {};
    let selected = [];
    let started = false;
    let polling = false;
    let pollVersion = 0;
    let timer = 0;
    let statusTimer = 0;
    const controllers = new Set();
    const btc = window.WSBBitcoinSpotPrice?.create({ onQuote: (quote) => {
      if (quote && selected.includes("BTC")) {
        publish("BTC", quote.price, quote.at, quote.source, "Live");
      } else onQuote?.(current());
    } });

    function current() {
      const now = Date.now();
      return Object.fromEntries(Object.entries(quotes).map(([code, quote]) => [code, {
        ...quote, live: quote.connected && now - quote.at < FRESH_MS,
      }]));
    }

    function scheduleStatus() {
      clearTimeout(statusTimer);
      if (!started || document.visibilityState === "hidden") return;
      const now = Date.now();
      const expiries = selected.map((code) => quotes[code])
        .filter((quote) => quote?.at + FRESH_MS > now)
        .map((quote) => quote.at + FRESH_MS);
      if (!expiries.length) return;
      statusTimer = setTimeout(() => {
        statusTimer = 0;
        onQuote?.(current());
        scheduleStatus();
      }, Math.max(1, Math.min(...expiries) - now));
    }

    function publish(code, usd, at, source, delay) {
      if (!started || !selected.includes(code) || !Number.isFinite(Number(usd)) || !(Number(usd) > 0) || !Number.isFinite(at)
          || at < (quotes[code]?.at || 0)) return;
      quotes[code] = { usd: Number(usd), at, source, delay, connected: true };
      scheduleStatus();
      onQuote?.(current());
    }

    async function fetchJson(url, options = {}) {
      const controller = new AbortController();
      controllers.add(controller);
      const timeout = setTimeout(() => controller.abort(), TIMEOUT_MS);
      try {
        const response = await fetch(url, { ...options, cache: "no-store", signal: controller.signal });
        if (!response.ok) throw new Error(`Quote feed returned ${response.status}`);
        return await response.json();
      } finally {
        clearTimeout(timeout);
        controllers.delete(controller);
      }
    }

    async function pollCrypto(code, version) {
      // Coinbase spot has no XMR/USD. Kraken uses legacy IDs for some USD markets.
      if (code !== "XMR") {
        try {
          const { data } = await fetchJson(`https://api.coinbase.com/v2/prices/${code}-USD/spot`);
          if (version !== pollVersion) return;
          if (data?.base === code && data.currency === "USD" && Number.isFinite(+data.amount) && +data.amount > 0) {
            publish(code, data.amount, Date.now(), "Coinbase", "Spot");
            return;
          }
        } catch (_) {
          if (version !== pollVersion) return;
        }
      }
      try {
        const pair = `${code}USD`;
        const data = await fetchJson(`https://api.kraken.com/0/public/Ticker?pair=${pair}`);
        if (version !== pollVersion) return;
        const ticker = data?.result?.[pair] ?? data?.result?.[`X${code}ZUSD`];
        const price = Number(ticker?.c?.[0]);
        if (data?.error?.length || !Number.isFinite(price) || price <= 0) throw new Error("Invalid USD ticker");
        publish(code, price, Date.now(), "Kraken", "Spot");
      } catch (_) {
        if (version === pollVersion && quotes[code]) quotes[code].connected = false;
      }
    }

    async function pollMetal(code, version) {
      try {
        const data = await fetchJson(`https://api.gold-api.com/price/${code}`);
        if (version !== pollVersion) return;
        const at = Date.parse(data?.updatedAt);
        if (data?.symbol !== code || data.currency !== "USD" || !(Number(data.price) > 0) || !Number.isFinite(+data.price)
            || !Number.isFinite(at) || Math.abs(Date.now() - at) > 180000) throw new Error("Stale metal quote");
        publish(code, data.price, Math.min(at, Date.now()), "Gold API", "Live");
      } catch (_) {
        if (version === pollVersion && quotes[code]) quotes[code].connected = false;
      }
    }

    async function pollFiat(codes, version) {
      if (!codes.length) return;
      const tickers = codes.flatMap((code) => INVERSE_ONLY.has(code)
        ? [`FX_IDC:USD${code}`] : [`FX_IDC:${code}USD`, `FX_IDC:USD${code}`]);
      try {
        const data = await fetchJson("https://scanner.tradingview.com/forex/scan", {
          method: "POST",
          headers: { "Content-Type": "text/plain" },
          body: JSON.stringify({ symbols: { tickers }, columns: ["close", "update_mode"] }),
        });
        if (version !== pollVersion) return;
        const receivedAt = Date.now();
        for (const code of codes) {
          const direct = !INVERSE_ONLY.has(code) && data?.data?.find((item) => item.s === `FX_IDC:${code}USD`);
          const inverse = data?.data?.find((item) => item.s === `FX_IDC:USD${code}`);
          const item = direct?.d?.[0] > 0 ? direct : inverse?.d?.[0] > 0 ? inverse : null;
          const mode = String(item?.d?.[1] || "");
          if (!item || !Number.isFinite(Number(item.d[0])) || !mode.includes("streaming")) {
            if (quotes[code]) quotes[code].connected = false;
            continue;
          }
          const usd = item === direct ? Number(item.d[0]) : 1 / Number(item.d[0]);
          const delaySeconds = Number(mode.match(/delayed_streaming_(\d+)/)?.[1]);
          publish(code, usd, receivedAt, "TradingView FX", delaySeconds > 0
            ? `${Math.round(delaySeconds / 60)}m delayed` : "Indicative");
        }
      } catch (_) {
        if (version !== pollVersion) return;
        for (const code of codes) if (quotes[code]) quotes[code].connected = false;
      }
    }

    function schedule(delay = POLL_MS) {
      clearTimeout(timer);
      if (started && document.visibilityState !== "hidden"
          && selected.some((code) => code !== "BTC" && code !== "USD")) {
        timer = setTimeout(poll, delay);
      }
    }

    async function poll() {
      if (!started || document.visibilityState === "hidden" || polling) return;
      polling = true;
      const version = ++pollVersion;
      const wanted = selected.filter((code) => code !== "USD" && code !== "BTC");
      try {
        await Promise.allSettled([
          pollFiat(wanted.filter((code) => !METALS.has(code) && !isCrypto(code)), version),
          ...wanted.filter((code) => METALS.has(code)).map((code) => pollMetal(code, version)),
          ...wanted.filter(isCrypto).map((code) => pollCrypto(code, version)),
        ]);
        if (version === pollVersion) onQuote?.(current());
      } finally {
        if (version === pollVersion) {
          polling = false;
          schedule();
        }
      }
    }

    function setSelection(codes) {
      const next = [...new Set(codes.filter((code) => code && code !== "USD" && !SNAPSHOT_ONLY.has(code)))];
      if (next.join("|") === selected.join("|")) return;
      selected = next;
      pollVersion += 1;
      polling = false;
      for (const controller of controllers) controller.abort();
      scheduleStatus();
      if (started && selected.includes("BTC")) btc?.start();
      else btc?.stop();
      schedule(0);
    }

    function start() {
      if (started) return;
      started = true;
      if (selected.includes("BTC")) btc?.start();
      scheduleStatus();
      schedule(0);
    }

    function stop() {
      started = false;
      pollVersion += 1;
      polling = false;
      clearTimeout(timer);
      clearTimeout(statusTimer);
      for (const controller of controllers) controller.abort();
      btc?.stop();
    }

    function resume() {
      if (!started) return;
      pollVersion += 1;
      polling = false;
      clearTimeout(timer);
      clearTimeout(statusTimer);
      for (const controller of controllers) controller.abort();
      if (document.visibilityState === "hidden") return;
      onQuote?.(current());
      scheduleStatus();
      schedule(0);
    }

    document.addEventListener("visibilitychange", resume);
    window.addEventListener("online", resume);
    window.addEventListener("pagehide", stop);
    window.addEventListener("pageshow", start);
    return { start, stop, setSelection, current };
  }

  window.WSBUoaLiveQuotes = Object.freeze({ create, project, publishedInstant });
}());
