#!/usr/bin/env python3
"""Exercise the live spent-rewards panel without running production automation."""
import csv
import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from browser_cdp import CdpSocket, QuietHandler, free_port, wait_for

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "webapps/patoshi_pattern/webapp_data"
CHROME = os.getenv("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


class Handler(QuietHandler):
    payload = {}
    request_count = 0
    csv_requests = 0

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.endswith("/patoshi_blocks.csv"):
            type(self).csv_requests += 1
        if not path.endswith("/patoshi_recent_spends.json"):
            return super().do_GET()
        type(self).request_count += 1
        data = json.dumps(self.payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    meta = json.loads((DATA / "patoshi_metadata.json").read_text())
    tip = int(meta["spending_height_last_queried_height"]) + 1
    captured = int(time.time() * 1000) + 10000
    first = tip - 143
    with (DATA / "patoshi_blocks.csv").open() as f:
        rows = list(csv.DictReader(f))
    origin = next(int(r["height"]) for r in rows
                  if r["is_spent"] == "0" and r["patoshi_updated"] == "1")
    base_spends = [[int(r["height"]), int(r["spending_height"]), int(r["spending_timestamp"])]
                   for r in rows if r["spending_height"] and r["spending_timestamp"]
                   and first <= int(r["spending_height"]) <= tip]

    def generation(offset, spends):
        return {"version": 1, "checked_at_ms": captured + offset, "tip": tip, "first": first, "spends": spends}

    Handler.payload = generation(0, base_spends)
    port = free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), lambda *a, **k: Handler(*a, directory=ROOT, **k))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    debug = free_port()
    try:
        with tempfile.TemporaryDirectory(prefix="patoshi-recent-spends-chrome-") as profile:
            browser = subprocess.Popen(
                [CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
                 f"--remote-debugging-port={debug}", "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                base = f"http://127.0.0.1:{debug}"
                wait_for(lambda: urllib.request.urlopen(base + "/json/version", timeout=1).read())
                req = urllib.request.Request(base + "/json/new?about:blank", method="PUT")
                cdp = CdpSocket(json.load(urllib.request.urlopen(req, timeout=3))["webSocketDebuggerUrl"])
                cdp.command("Page.navigate", {"url": f"http://127.0.0.1:{port}/webapps/patoshi_pattern/dashboard.html"})
                wait_for(lambda: cdp.evaluate("""
                    getComputedStyle(document.querySelector('#loadingRing')).display === 'none' &&
                    Number(document.querySelector('#endRange').max) > 1
                """), description="base dashboard ready")
                wait_for(lambda: Handler.request_count >= 1, description="closed-panel chart checks the live feed")
                time.sleep(.2)
                initial_csv_requests = Handler.csv_requests
                def spent_count():
                    return cdp.evaluate("Number(document.querySelector('#kpiPatoshiSub').textContent.split('/')[0].replaceAll(',', ''))")
                baseline = spent_count()
                Handler.payload = generation(1, [*base_spends, [origin, tip, 1796769879]])
                cdp.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                wait_for(lambda: spent_count() == baseline + 1, description="chart KPI updates with panel closed")
                cdp.evaluate("document.querySelector('#spentRewardsPanelBtn').click()")
                selector = f'.spent-reward-item[data-height="{origin}"]'
                query = "document.querySelector(" + json.dumps(selector) + ")"
                wait_for(lambda: cdp.evaluate(query + "?.querySelector('.spent-reward-date').textContent"),
                         description="new confirmed spend appears")
                assert cdp.evaluate(query + ".querySelector('.is-patoshi') !== null")
                assert "2026-12-08 22:44 UTC" == cdp.evaluate(query + ".querySelector('.spent-reward-date').textContent")
                time.sleep(.2)
                request_count = Handler.request_count
                Handler.payload = generation(2, [[origin, tip, 0]])
                cdp.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                wait_for(lambda: Handler.request_count > request_count)
                time.sleep(.2)
                assert cdp.evaluate(query + " !== null"), "invalid feed cleared good data"
                Handler.payload = generation(3, base_spends)
                cdp.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
                wait_for(lambda: cdp.evaluate(query + " === null"), description="reorg removes orphaned spend")
                assert spent_count() == baseline, "chart KPI did not roll back"
                assert Handler.csv_requests == initial_csv_requests, "live panel refetched full historical CSV"
                print("Passed: chart and side panel update together, preserve labels, and handle reorg without CSV reload")
            finally:
                browser.terminate()
                browser.wait(timeout=12)
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
