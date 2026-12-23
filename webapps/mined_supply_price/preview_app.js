(function () {
  "use strict";
  const P = window.WSBPreviewShared, Chart = window.WSBMinedSupplyPriceChart;
  const canvas = document.getElementById("previewCanvas");
  let installed = null, refresher;
  const spotFeed = window.WSBBitcoinSpotPrice?.create({ onQuote: () => refresher?.requestPresent("live-price") });
  const blocks = window.WSBMinedSupplyLive.create({ onChange: () => refresher?.requestPresent("block") });
  function render() {
    if (!installed) return false;
    const rect = canvas.getBoundingClientRect(), width = Math.max(1, Math.round(rect.width)), height = Math.max(1, Math.round(rect.height));
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const visibleRows = blocks.project(Chart.withLiveQuote(installed.rows, spotFeed?.newerThan(installed.publishedAt)));
    Chart.render(ctx, width, height, visibleRows, visibleRows.length - 1,
      { theme: document.documentElement.dataset.theme === "light" ? "light" : "dark", preview: true, previewInsets: P.chartInsets(width, height) });
    const last = visibleRows.at(-1);
    canvas.dataset.endDate = last.iso;
    canvas.dataset.height = last.height;
    canvas.dataset.supply = last.supply;
    canvas.setAttribute("aria-label", "Bitcoin mined supply and price. " + Chart.summary(last).supply + " BTC at block " + last.height);
    return true;
  }
  P.initThemeSync({ onThemeChanged: () => refresher?.requestPresent("theme") });
  refresher = P.createDataRefresher({ filename: "mined_supply_price.png", urls: ["../../assets/daily_price_metadata.json"],
    getInstalledSignature: () => installed?.signature || "", prepare: (context) => Chart.prepareCandidate(context.fetchFresh),
    commit: (candidate) => {
      if (installed && (candidate.rows.at(-1).time < installed.rows.at(-1).time ||
          candidate.rows.at(-1).height < installed.rows.at(-1).height)) throw new Error("Older mined supply publication.");
      installed = candidate;
      return { present: true };
    }, present: render,
    onError: (error) => console.warn("Mined Supply and Price preview retained its last complete history.", error),
  });
  window.addEventListener("resize", () => refresher.requestPresent("resize"));
  function start() { spotFeed?.start(); blocks.start(); }
  window.addEventListener("pagehide", () => { spotFeed?.stop(); blocks.stop(); });
  window.addEventListener("pageshow", start);
  start();
  refresher.start();
}());
