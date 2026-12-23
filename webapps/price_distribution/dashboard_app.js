window.WSBPriceDistributionDashboard = window.WSBDailyHistoryDashboard({
  slug: "price_distribution", title: "Price Distribution", chart: window.WSBPriceDistributionChart,
  createLiveBlocks(options) {
    const feed = window.WSBBitcoinChainTip.createWithPublication(options);
    function project(rows) {
      if (!rows.length) return rows;
      const tip = feed.current(rows.at(-1).height, rows.at(-2)?.height);
      if (!tip) return rows;
      const copy = rows.slice();
      copy[copy.length - 1] = { ...rows.at(-1), height: tip.height, blockSource: tip.source, minedAt: tip.minedAt };
      return copy;
    }
    return { ...feed, project };
  },
  storageKey: "wsb_price_distribution_view_v1",
  expandedClass: "price-distribution-dashboard-expanded", expandedMessage: "wsb-price-distribution-dashboard-expanded",
  kpis: (s) => [["kpiAge", s.age], ["kpiPrice", s.price]],
  description: (s) => `Bitcoin price ${s.price} at block ${s.height}; network age ${s.age}. Daily observations grouped by price range, including Not Valued.`,
});
