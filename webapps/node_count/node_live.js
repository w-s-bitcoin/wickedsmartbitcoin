/* Software estimates are a distinct sample, never a revision to daily history. */
(function () {
  "use strict";
  const URL = "https://luke.dashjr.org/programs/bitcoin/files/charts/data/uainfo.json";
  const core = new Set(["bitcoin-qt", "satoshi"]);
  const knots = new Set(["knots", "next", "next-test", "ljr", "eligius"]);
  const mapped = new Set(["bitcoinunlimited", "breadwallet", "btcd", "btcwire", "multibithd",
    "nbitcoin-bitcoin", "therealbitcoin", "classic"]);

  function parse(payload, at, now = Date.now()) {
    if (!Number.isFinite(at) || at > now + 60000 || !payload || Array.isArray(payload)) return null;
    const details = [];
    const counts = { listening: 0, est_unreachable: 0, knots_count: 0, core_v30_count: 0, bip110_count: 0 };
    for (const [raw, item] of Object.entries(payload)) {
      const listening = item?.listening;
      const unreachable = item?.est_unreachable;
      if (![listening, unreachable].every(x => Number.isSafeInteger(x) && x >= 0)) return null;
      const total = listening + unreachable;
      if (!total) continue;
      const ua = raw.replace(/\([^)]*\)/g, "").replace(/\/{2,}/g, "/").replace(/[<>&"']/g, "");
      const token = ua.replace(/^\/+/, "").split(/[/:]/)[0].toLowerCase();
      const version = ua.match(/Satoshi:(\d+)(?:\.(\d+))?(?:\.(\d+))?/);
      const major = version?.[1];
      const main = major === "0" && version[2] ? "0." + version[2] : major;
      const software = /bip110/i.test(ua) ? "BIP110"
        : ua.includes("Knots:") || token.includes("knots") || knots.has(token) ? "Bitcoin Knots"
        : core.has(token) || ua.includes("Bitcoin Core") ? "Bitcoin Core" : "other";
      // Match the publisher's exclusion of unrecognized non-listening agents.
      if (software === "other" && !listening && !mapped.has(token) && !/^bither1\./.test(token)) continue;
      counts.listening += listening;
      counts.est_unreachable += unreachable;
      if (software === "Bitcoin Core" && Number(major) >= 30) counts.core_v30_count += total;
      if (software === "Bitcoin Knots" || software === "BIP110") counts.knots_count += total;
      if (software === "BIP110" || (major === "29" && /knots:20260508/i.test(ua))) counts.bip110_count += total;
      details.push({ ua, software, listening, est_unreachable: unreachable, total_count: total,
        main_version: main ? "v" + main : "unknown",
        sub_version: version?.[2] ? "v" + version.slice(1).filter(Boolean).join(".") : "unknown" });
    }
    counts.total_count = counts.listening + counts.est_unreachable;
    if (details.length < 30 || !counts.core_v30_count || !counts.knots_count || !counts.listening) return null;
    return { at, counts, details };
  }

  async function load(signal) {
    const response = await fetch(URL, { cache: "no-store", signal });
    if (!response.ok) return null;
    return parse(await response.json(), Date.parse(response.headers.get("Last-Modified")));
  }

  function create(getRows, getPublication, present) {
    let latest = null;
    function usable(candidate) {
      const last = getRows().at(-1);
      if (!last || !candidate || candidate.at <= Date.parse(last.datetime)) return false;
      // The publication clock is the job finish time. Never fall back to an earlier sample hour.
      const publishedHour = Math.floor(Date.parse(getPublication()) / 3600000) * 3600000;
      const ratio = candidate.counts.total_count / Number(last.total_count);
      return candidate.at >= publishedHour && ratio > 0.5 && ratio < 2;
    }
    function current() { return usable(latest) ? latest : null; }
    const refresh = window.WSBLiveSnapshot.start(load, sample => {
      if (!usable(sample) || sample.at <= (latest?.at || 0)) return;
      latest = sample;
      present();
    });
    return { current, refresh };
  }

  window.WSBNodeLive = { parse, create };
})();
