/* Visible-page polling. Late responses from a prior connection cannot commit. */
(function () {
  "use strict";
  function start(load, install, interval = 300000) {
    let timer, active, closed = false;
    function cancel() {
      clearTimeout(timer);
      active?.abort();
      active = null;
    }
    async function refresh() {
      cancel();
      if (closed || document.visibilityState === "hidden") return;
      const controller = active = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 18000);
      try {
        const result = await load(controller.signal);
        if (controller === active && !controller.signal.aborted && result) install(result);
      } catch (error) {
        if (!controller.signal.aborted) console.warn("Live snapshot deferred", error.message);
      } finally {
        clearTimeout(timeout);
        if (controller === active) {
          active = null;
          timer = setTimeout(refresh, interval);
        }
      }
    }
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("online", refresh);
    window.addEventListener("pagehide", () => { closed = true; cancel(); });
    window.addEventListener("pageshow", event => {
      if (!closed && !event.persisted) return;
      closed = false;
      refresh();
    });
    refresh();
    return refresh;
  }
  window.WSBLiveSnapshot = { start };
})();
