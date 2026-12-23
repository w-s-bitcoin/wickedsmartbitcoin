/* Only the latest view follows the chain. The daily series stays immutable. */
(function () {
  "use strict";
  const { scheduledSupplySats, subsidySats } = window.WSBBitcoinChainTip;
  const validHeight = height => Number.isSafeInteger(height) && height >= 0 && height <= 0xffffffff;

  async function prepareCandidate(fetchFresh) {
    const candidate = await window.WSBDailyPriceHistory.prepareCandidate(fetchFresh);
    // Reconcile the entire hourly generation, including any days missed offline.
    for (const row of candidate.rows) {
      if (!validHeight(row.height) || Math.round(row.supply * 1e8) !== scheduledSupplySats(row.height)) {
        throw new Error("Published mined supply disagrees with the subsidy schedule.");
      }
    }
    return candidate;
  }

  function publishedTip(data) {
    const height = data?.block_height, time = data?.block_time_utc;
    if (!validHeight(height) || data.subsidy_sats !== subsidySats(height)
        || !/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC$/.test(time)) return null;
    const utc = time.slice(0, 19).replace(" ", "T"), minedAt = Date.parse(utc + "Z");
    if (!(minedAt > 0) || new Date(minedAt).toISOString().slice(0, 19) !== utc) return null;
    // top_kpis.supply_btc measures claimed rewards. Only use the block here.
    return { height, minedAt, source: "Published block" };
  }

  function create({ onChange }) {
    let network = null, published = null, reorgCeiling = -1;
    let active = false, timer, pending;
    const feed = window.WSBBitcoinChainTip.create({
      onTip(tip) {
        if (!validHeight(tip.height)) return;
        // A confirmed shorter branch wins over cached pre-reorg publications.
        if (tip.reorg) reorgCeiling = Math.max(reorgCeiling, network?.height ?? -1, published?.height ?? -1);
        if (tip.height >= reorgCeiling) reorgCeiling = -1;
        network = tip;
        onChange();
      },
      onStatus: () => onChange(),
    });

    function project(rows) {
      const last = rows.at(-1);
      if (!last) return rows;
      const floor = Math.max(last.height, published?.height ?? -1);
      let tip = published;
      if (network && (network.height >= floor || floor <= reorgCeiling)) {
        tip = { ...network, source: feed.isLive() ? "Live network block" : "Last network block" };
      } else if (!published || published.height < last.height) return rows;
      if (tip.height < (rows.at(-2)?.height ?? 0)) return rows;
      const copy = rows.slice();
      copy[copy.length - 1] = { ...last, height: tip.height, supply: scheduledSupplySats(tip.height) / 1e8,
        blockSource: tip.source, minedAt: tip.minedAt };
      return copy;
    }

    async function checkPublication() {
      if (!active || document.hidden || pending) return;
      const request = new AbortController();
      pending = request;
      const timeout = setTimeout(() => request.abort(), 8000);
      try {
        const response = await fetch("../../assets/top_kpis.json", { cache: "no-store", signal: request.signal });
        if (!response.ok) return;
        const tip = publishedTip(await response.json());
        if (!tip || request.signal.aborted || tip.height < (published?.height ?? -1)
            || (tip.height === published?.height && tip.minedAt === published.minedAt)) return;
        published = tip;
        onChange();
      } catch (_) {
        // Keep the last validated height through a failed or interrupted deployment.
      } finally {
        clearTimeout(timeout);
        if (pending === request) pending = null;
      }
    }

    function start() {
      if (active) return;
      active = true;
      feed.start();
      checkPublication();
      timer = setInterval(checkPublication, 60000);
      document.addEventListener("visibilitychange", checkPublication);
      window.addEventListener("online", checkPublication);
    }
    function stop() {
      active = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", checkPublication);
      window.removeEventListener("online", checkPublication);
      pending?.abort();
      pending = null;
      feed.stop();
    }
    async function refresh() {
      await Promise.all([feed.refresh(), feed.isLive() ? null : checkPublication()]);
    }
    return { start, stop, project, refresh };
  }

  window.WSBMinedSupplyLive = { create, prepareCandidate };
}());
