/* Only the latest view follows the chain. The daily series stays immutable. */
(function () {
  "use strict";
  const { scheduledSupplySats } = window.WSBBitcoinChainTip;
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

  function create(options) {
    const feed = window.WSBBitcoinChainTip.createWithPublication(options);
    function project(rows) {
      const last = rows.at(-1);
      if (!last) return rows;
      const tip = feed.current(last.height, rows.at(-2)?.height);
      if (!tip) return rows;
      const copy = rows.slice();
      copy[copy.length - 1] = { ...last, height: tip.height, supply: scheduledSupplySats(tip.height) / 1e8,
        blockSource: tip.source, minedAt: tip.minedAt };
      return copy;
    }

    return { ...feed, project };
  }

  window.WSBMinedSupplyLive = { create, prepareCandidate };
}());
