#!/usr/bin/env python3
"""Live BTC/USD endpoints with isolated quotes and in-memory daily publications."""
import hashlib
import json
import subprocess
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from test_dca_live_price_browser import FEED_SHIM
from test_stage4_live_refresh import SnapshotHandler, build_data_snapshot
from browser_cdp import CdpSocket, free_port, wait_for
from test_uoa_casascius_scale_browser import CHROME, encoded

ROOT = Path(__file__).resolve().parents[1]
CSV = "/assets/daily_price.csv"
MARKER = "/assets/daily_price_metadata.json"
SHIM = FEED_SHIM + """
(() => {
  const clock = Date;
  window.now = clock.parse('__DAY__T00:05:00Z');
  window.Date = class extends clock {
    constructor(...args) { super(...(args.length ? args : [window.now])); }
    static now() { return window.now; }
  };
  window.errors = [];
  addEventListener('error', e => errors.push(e.message));
  addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
  window.emit = price => window.__dcaTestSocket.emit(price);
  window.resume = () => {
    window.dispatchEvent(new Event('pagehide'));
    window.dispatchEvent(new Event('pageshow'));
  };
  window.thumb = () => document.querySelector('.balance-chart-canvas')?._balanceChartMeta;
  window.full = () => document.querySelector('.balance-chart-full-canvas')?._balanceChartMeta;
  window.statusButton = () => document.querySelector('[data-balance-chart-unit="usd"]');
  window.requestPrices = () => (window.WSBPreviewShared?.getDataRefresher('uoa.png')
    || window.WSBWebappDataAutoRefresh).requestCheck('fixture');
  const line = CanvasRenderingContext2D.prototype.lineTo;
  const begin = CanvasRenderingContext2D.prototype.beginPath;
  CanvasRenderingContext2D.prototype.beginPath = function(...args) {
    if (this.canvas.id.endsWith('Chart')) this.canvas.lines = [];
    return begin.apply(this, args);
  };
  CanvasRenderingContext2D.prototype.lineTo = function(x,y) {
    this.canvas.lines?.push(y);
    return line.call(this, x, y);
  };
})();
"""


def publish(base, hour):
    # Replace both files as one fixture snapshot. Never touch checkout data.
    snapshot = base.copy()
    marker = json.loads(base[MARKER])
    rows = base[CSV].decode().splitlines()
    fields = rows[-1].split(',')
    fields[1] = marker['latest_timestamp'] = f"{marker['latest_date']} {hour:02d}:00:00"
    rows[-1] = ','.join(fields)
    snapshot[CSV] = ('\n'.join(rows) + '\n').encode()
    marker['artifact']['sha256'] = hashlib.sha256(snapshot[CSV]).hexdigest()
    snapshot[MARKER] = json.dumps(marker).encode()
    SnapshotHandler.snapshot = snapshot


def check_historical_zoom(cdp, wait):
    # Drag on the expanded chart. A new price should move only the thumbnail.
    x, y, w, h = cdp.evaluate("""(() => {
      const rect = document.querySelector('.balance-chart-full-canvas').getBoundingClientRect();
      const m = full();
      return [rect.left + m.pad.left, rect.top + m.pad.top, m.plotW, m.plotH];
    })()""")
    for kind, fraction in [('mousePressed', .2), ('mouseMoved', .75), ('mouseReleased', .75)]:
        cdp.command('Input.dispatchMouseEvent', dict(type=kind, x=x+w*fraction, y=y+h*fraction,
                    button='left', buttons=int(kind != 'mouseReleased'), clickCount=1))
    wait("full().maxTime < full().fullMaxTime && !statusButton().dataset.priceSource", 'historical zoom')
    cdp.evaluate("""window.viewSnapshot = () => JSON.stringify([full().minTime, full().maxTime,
      full().yMin, full().yMax, full().chartPoints]);
      window.zoomed = viewSnapshot(); window.initial = thumb().points.at(-1).minted;
      window.now += 1000; emit(92000); true""")
    wait("thumb().points.at(-1).minted !== initial", 'new price on full-range thumbnail')
    assert cdp.evaluate("viewSnapshot() === zoomed && !statusButton().dataset.priceSource")
    cdp.evaluate(f"""document.querySelector('.balance-chart-full-canvas').dispatchEvent(
      new MouseEvent('dblclick', {{bubbles:true, clientX:{x+w/2}, clientY:{y+h/2}}})); true""")
    wait("statusButton().dataset.priceSource==='live' && full().points.at(-1).minted === thumb().points.at(-1).minted",
         'current quote on zoom reset')


def check(cdp, origin, card, base):
    def wait(js, label):
        wait_for(lambda: cdp.evaluate(js), timeout=40, description=label)

    publish(base, 0)
    state = {'coin': 'cas_1btc_2011_s1', 'chartOpen': True, 'chartMode': 'balance', 'balanceUnit': 'usd',
             'view': {'running': False}, 'panels': {'left': True, 'bottom': True, 'right': True}}
    path = 'uoa/preview.html' if card else 'casascius_explorer/dashboard.html?state=' + encoded(state)
    cdp.command('Page.navigate', {'url': origin + '/webapps/' + path})
    source = 'leftChart.dataset.priceSource' if card else 'statusButton()?.dataset.priceSource'
    wait("window.__dcaTestSocket && " + source + "==='published'", 'published USD values')
    if card:
        cdp.evaluate("""window.before=[leftChart.lines,rightChart.lines]; window.h=leftChart.dataset.height; true""")
    else:
        wait("thumb()?.points.length && full()?.points.length", 'thumbnail and main balance history')
        cdp.evaluate("""window.prior=JSON.stringify(full().points.slice(0,-1));
          window.baseUsd=full().points.at(-1); true""")
    cdp.evaluate("emit(98765); true")
    wait(source + "==='live'", 'first live quote')
    if card:
        assert cdp.evaluate("""[leftChart,rightChart].every((c,i) => c.lines.length===before[i].length
          && c.lines.at(-1)!==before[i].at(-1) && c.dataset.priceSource==='live'
          && c.getAttribute('aria-description').includes('98,765')) && leftChart.dataset.height===h""")
    else:
        price = float(base[CSV].decode().splitlines()[-1].split(',')[2])
        assert cdp.evaluate(f"""baseUsd.minted>0 && [thumb(),full()].every(m => m.unit==='usd'
          && JSON.stringify(m.points.slice(0,-1))===prior && ['active','redeemed','minted'].every(k =>
             Math.abs(m.points.at(-1)[k]-baseUsd[k]/{price}*98765)<0.001))""")
        check_historical_zoom(cdp, wait)
        cdp.evaluate("""document.querySelector('[data-balance-chart-unit="btc"]').click(); true""")
        wait("full().unit==='btc' && !statusButton().dataset.priceSource", 'BTC display')
        assert cdp.evaluate(f"Math.abs(full().points.at(-1).minted-baseUsd.minted/{price})<1e-8")
        cdp.evaluate("statusButton().click(); true")
        wait("full().unit==='usd' && statusButton().dataset.priceSource==='live'", 'USD restored')
    cdp.evaluate("window.now+=3600000; resume(); true")
    wait(source + "==='retained'", 'retain last good quote through outage')
    publish(base, 1)
    cdp.evaluate("requestPrices(); true")
    wait(source + "==='published'", 'newer publication supersedes retained quote')
    if not card:
        assert cdp.evaluate("full().points.at(-1).minted===baseUsd.minted")
    cdp.evaluate("window.now+=3*86400000; emit(111222); true")
    wait(source + "==='live'", 'live valuation after three-day gap')
    if card:
        assert cdp.evaluate("""[leftChart,rightChart].every((c,i) => c.lines.length===before[i].length+1
          && c.getAttribute('aria-description').includes('111,222'))""")
    else:
        assert cdp.evaluate(f"""[thumb(),full()].every(m => m.points.at(-1).time===baseUsd.time+3*86400
          && Math.abs(m.points.at(-1).minted-baseUsd.minted/{price}*111222)<0.001
          && m.points.at(-4).minted===baseUsd.minted)""")
    assert not cdp.evaluate("errors"), cdp.evaluate("errors")
    print("Passed", path.split('?')[0], flush=True)


def main():
    base = build_data_snapshot()
    day = json.loads(base[MARKER])['latest_date']
    server = ThreadingHTTPServer(('127.0.0.1', 0),
        lambda *a, **kw: SnapshotHandler(*a, directory=str(ROOT), **kw))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix='wsb-usd-') as profile:
        port = free_port()
        chrome = subprocess.Popen([CHROME, '--headless=new', '--disable-gpu', '--no-first-run',
            '--window-size=1440,1000', '--remote-allow-origins=*', f'--remote-debugging-port={port}',
            f'--user-data-dir={profile}', 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_for(lambda: urllib.request.urlopen(f'http://127.0.0.1:{port}/json/version', timeout=.5).read())
            tab = json.load(urllib.request.urlopen(urllib.request.Request(
                f'http://127.0.0.1:{port}/json/new?about:blank', method='PUT')))
            cdp = CdpSocket(tab['webSocketDebuggerUrl'])
            cdp.command('Page.enable')
            cdp.command('Page.addScriptToEvaluateOnNewDocument', {'source': SHIM.replace('__DAY__', day)})
            for card in [True, False]:
                try:
                    check(cdp, f'http://127.0.0.1:{server.server_port}', card, base)
                except Exception:
                    print(cdp.evaluate("""({errors, button:statusButton()?.outerHTML, unit:full()?.unit,
                      left:document.querySelector('#leftChart')?.outerHTML, socket:!!window.__dcaTestSocket})"""))
                    raise
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    main()
