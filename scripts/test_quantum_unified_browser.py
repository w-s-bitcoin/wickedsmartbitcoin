#!/usr/bin/env python3
"""Local Pages benchmark using an isolated Chrome profile and a shared bandwidth cap."""
import argparse
import base64
import gzip
import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from browser_cdp import CdpSocket, QuietHandler, free_port, wait_for

CHROME = os.environ.get("CHROME_BIN", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PROFILES = {"desktop": (1440, 900, 1, 50, 25), "mobile": (390, 844, 4, 8, 100),
            "slow": (390, 844, 4, 2, 200), "desktop-slow": (1440, 900, 1, 2, 200)}
ADDRESS = "1KLy2ovPCAReZr7bzBoHULrx7uAnC1AaEV"
DASHBOARD = "webapps/quantum_exposure_v3"


class Handler(QuietHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        target = (self.server.root / path.lstrip("/")).resolve()
        if not target.is_relative_to(self.server.root) or not target.is_file():
            self.send_error(404)
            return
        data = target.read_bytes()
        if self.server.bad_index and "/explore/v" in path:
            index = json.loads(data)
            index["block"] = "0" * 64
            data = json.dumps(index).encode()
        if self.server.bad_part and "/explore/" in path and path.endswith(".bin"):
            data = data[:-1]
        compressed = target.suffix in (".html", ".js", ".css", ".json", ".svg", ".csv")
        if compressed:
            data = gzip.compress(data, compresslevel=6, mtime=0)
        s = self.server
        time.sleep(s.latency)
        try:
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(str(target)))
            self.send_header("Cache-Control", "no-store")
            if compressed:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            for i in range(0, len(data), 16384):
                chunk = data[i:i + 16384]
                with s.lock:
                    s.available = max(s.available, time.monotonic()) + len(chunk) / s.rate
                    delay = s.available - time.monotonic()
                time.sleep(max(0, delay))
                self.wfile.write(chunk)
                with s.lock:
                    s.sent += len(chunk)
            s.paths.append((path, len(data)))
        except (BrokenPipeError, ConnectionResetError):
            pass


INIT = r"""
window.errors = [];
addEventListener('error', e => errors.push(e.message));
addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
window.framesOver50 = [];
new PerformanceObserver(l => framesOver50.push(...l.getEntries().map(t=>t.duration))).observe({type:'longtask'});
window.readyPromise = new Promise(resolve=>{
  const observer = new MutationObserver(()=>{
    if (!document.querySelector('.top-item a.group-link') || !/\d/.test(document.getElementById('kpiExposedPubkeys').textContent)) return;
    observer.disconnect();
    requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(performance.timeOrigin+performance.now()-parent.performance.timeOrigin)));
  });
  observer.observe(document,{subtree:true,childList:true});
});
window.runQuery = async (action, test) => {
  const start = performance.now();
  const from = framesOver50.length;
  action();
  return new Promise(resolve=>{
    function check() {
      const passed = test();
      const error = document.querySelector('#explorerRetry:not([hidden])');
      if (!passed && !error && performance.now()-start<150000) return requestAnimationFrame(check);
      requestAnimationFrame(()=>resolve({ms:Math.round(performance.now()-start), ok:!!passed,
        maxTask:Math.max(0,...framesOver50.slice(from)), rows:document.querySelectorAll('.top-item').length,
        count:document.getElementById('kpiExposedPubkeys').textContent,
        status:document.querySelector('#explorerStatus')?.textContent}));
    }
    requestAnimationFrame(check);
  });
};
window.setInput = (id,value,type='input') => {
  const el=document.getElementById(id);
  el.value=value;
  el.dispatchEvent(new Event(type,{bubbles:true}));
};
"""


def run(args, profile, first=None):
    width, height, cpu, mbps, rtt = PROFILES[profile]
    mobile = width < 800
    metrics = dict(profile=profile, width=width, height=height, cpu=cpu, mbps=mbps, rtt=rtt,
                   baseline=args.baseline)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.bad_index = server.bad_part = False
    server.root = args.root.resolve()
    server.latency = rtt / 1000
    server.lock, server.rate, server.available = threading.Lock(), mbps * 125000, 0
    server.paths, server.sent = [], 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = free_port()
    with tempfile.TemporaryDirectory(prefix="wsb-quantum-bench-", ignore_cleanup_errors=True) as tmp:
        chrome = subprocess.Popen([
            CHROME, "--headless=new", "--disable-gpu", "--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            f"--remote-debugging-port={port}", f"--user-data-dir={tmp}", "about:blank"
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            api = f"http://127.0.0.1:{port}/json"
            wait_for(lambda: urllib.request.urlopen(api+"/version", timeout=.5).read(), description="Chrome")
            target = json.load(urllib.request.urlopen(urllib.request.Request(api+"/new?about:blank", method="PUT")))
            cdp = CdpSocket(target["webSocketDebuggerUrl"])
            cdp.sock.settimeout(180)
            metrics["browser"] = cdp.command("Browser.getVersion")["product"]
            for name in ["Page", "Runtime"]:
                cdp.command(name + ".enable")
            cdp.command("Page.addScriptToEvaluateOnNewDocument", {"source": INIT})
            cdp.command("Emulation.setDeviceMetricsOverride", dict(width=width, height=height,
                        deviceScaleFactor=2 if mobile else 1, mobile=mobile))
            cdp.command("Emulation.setTouchEmulationEnabled", {"enabled": mobile})
            cdp.command("Emulation.setCPUThrottlingRate", {"rate": cpu})

            def frame(expr):
                return cdp.evaluate("document.getElementById('modal-embed').contentWindow.eval("+json.dumps(expr)+")")

            def record(name, result, before, start):
                result.update(bytes=server.sent-before, requests=len(server.paths)-start)
                metrics[name] = result
                print(profile, name, result, flush=True)

            def visit(name):
                before, start = server.sent, len(server.paths)
                cdp.command("Page.navigate", {"url": f"http://127.0.0.1:{server.server_port}/bitcoin_quantum_exposure.html?run={name}"})
                wait_for(lambda: cdp.evaluate("document.getElementById('modal-embed')?.contentDocument?.querySelectorAll('.top-item a.group-link').length>0"),
                         timeout=65, description="initial results")
                ready = frame("readyPromise")
                result = frame("""({rows:document.querySelectorAll('.top-item').length,
                    snapshot:document.getElementById('snapshotFilter').value,
                    count:document.getElementById('kpiExposedPubkeys').textContent,
                    overflow:document.documentElement.scrollWidth-innerWidth,
                    slider:!!document.querySelector('#balanceFilterSlider').offsetWidth,
                    mode:!!document.querySelector('#runtimeModeToggle'),maxTask:Math.max(0,...framesOver50)})""")
                result["ms"] = round(ready)
                record(name, result, before, start)
                if not args.baseline:
                    assert result["slider"] and not result["mode"] and result["overflow"] <= 1
                    assert not any("/explore/v" in p or "explorer_worker" in p for p, _ in server.paths[start:])
                if name == "cold" and args.capture:
                    image = cdp.command("Page.captureScreenshot", {"format": "png"})
                    args.output.with_name(profile+".png").write_bytes(base64.b64decode(image["data"]))
                time.sleep(1.5)

            def step(name, action, test):
                before, start = server.sent, len(server.paths)
                result = frame("runQuery(()=>{"+action+"},()=>("+test+"))")
                record(name, result, before, start)
                if not result["ok"] and not args.baseline:
                    raise AssertionError(name)
                return result["ok"]

            def search(name):
                return step(name, f"setInput('topExposureAddressSearch','{ADDRESS}')",
                            f"""[...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")

            def clear():
                step("clear" if "clear" not in metrics else "clear"+str(1+sum(k.startswith("clear") for k in metrics)), "setInput('topExposureAddressSearch','')", "document.querySelectorAll('.top-item').length>=50")

            def layout():
                return frame("""(() => {
                    const fields = [...document.querySelectorAll('.top-filters > :is(label,.filter-label)')];
                    const slots = [...fields, ...document.querySelectorAll(
                        '.top-kpis .kpi, #scriptPanelModeToggle, #topExposuresFilters, .explorer-pagination, #topExposuresList')];
                    const overlap = fields.some((field, i) => {
                        const a = field.getBoundingClientRect();
                        return !a.width || field.scrollWidth > field.clientWidth + 2 ||
                            fields.slice(i+1).some(next => {
                                const b = next.getBoundingClientRect();
                                return a.right > b.left && a.bottom > b.top && a.top < b.bottom;
                            });
                    });
                    if (overlap || fields.length !== 5) throw Error('Misaligned threshold controls');
                    return slots.map(node => {
                        const box = node.getBoundingClientRect();
                        return [box.left, box.top + scrollY, box.width].map(Math.round);
                    });
                })()""")

            visit("cold")
            if args.offchain:
                wait_for(lambda: frame("offchainIndex.size>=30 && bchIndex.size>=51"), timeout=40,
                         description="Both disclosure series")
                metrics["reserves"] = frame("""(async () => {
                  const el = id => document.getElementById(id);
                  const toggle = el('includeOffchain'), fork = el('includeBch'), filters = readFilters();
                  const kpi = aggregateAllKpis(filters);
                  const read = id => el(id).textContent;
                  const before = read('kpiExposedSupply'), supply = read('kpiSupply');
                  const [bch,proof] = [bchIndex,offchainIndex].map(i=>disclosureSnapshot(state.snapshotHeight,state.aggregatesRows,i));
                  const checks = {initial:!toggle.checked && !fork.checked && !!proof && !!bch};
                  if (!proof || !bch) return checks;
                  const matches = sources => {
                    const k = sources.reduce((v,r)=>QuantumBch.add(v,disclosureSelection(r,filters)),kpi);
                    return read('kpiExposedSupply').startsWith(formatInt(Math.floor(k.exposed_supply_sats/1e8))+' BTC')
                      && read('kpiExposedUtxos')===formatInt(k.exposed_utxo_count)
                      && read('kpiExposedPubkeys')===formatInt(k.exposed_pubkey_count) && read('kpiSupply')===supply;
                  };
                  toggle.click();
                  checks.only = matches([proof]) && !!document.querySelector('#kpiSupplyBreakdown .seg-offchain')
                    && !el('bchScope').hidden && !el('offchainLegend').hidden && !isDefaultFilterState();
                  fork.click();
                  checks.both = matches([proof,bch]) && !!document.querySelector('#kpiSupplyBreakdown .seg-bch');
                  const saved=decodeShareState(new URL(buildShareableDashboardUrl()).searchParams.get("state"));
                  checks.share = saved.offchain===1 && saved.bch===1 && readPersistedFilters()?.includeOffchain===true;
                  const bars=buildScriptBarsData(filters,bch,proof);
                  checks.bars=bars.every(r=>r.fullExposedTotal+r.fullNonExposedSupplySats===r.fullTotalSupplySats)
                    && bars.reduce((s,r)=>s+r.fullExposedOffchain,0)===disclosureSelection(proof,filters)[0]
                    && bars.every(r=>!r.fullExposedOffchain || ['P2SH','P2WSH'].includes(r.scriptType));
                  checks.filters=disclosureSelection(proof,{...filters,scriptTypes:['P2PKH']})[0]===0
                    && disclosureSelection(proof,{...filters,spendActivities:['active']})[0]===0
                    && !showDisclosures({...filters,topExposureAddressQuery:'x'}).some(Boolean)
                    && el('bchScope').hidden;
                  showDisclosures(filters);
                  const cached = offchainIndex, original = window.fetch;
                  window.fetch=async()=>new Response('{"version":2,"rows":[]}');
                  try {await refreshDisclosure('offchain')} finally {window.fetch=original}
                  checks.atomic=cached===offchainIndex && matches([proof,bch]);
                  toggle.click();
                  checks.bchAlone=matches([bch]) && !el('bchScope').hidden;
                  fork.click();
                  checks.off=read('kpiExposedSupply')===before && el('bchScope').hidden;
                  checks.layout=document.documentElement.scrollWidth<=innerWidth+1
                    && el('offchainControl').getBoundingClientRect().right<=innerWidth+1;
                  return checks;
                })()""")
                print(profile,"reserve proofs",metrics["reserves"],flush=True)
                assert len(metrics["reserves"])>=9 and all(metrics["reserves"].values()),metrics["reserves"]
                step("reservesHistory", """document.getElementById('includeOffchain').click();
                    document.getElementById('includeBch').click();
                    document.getElementById('scriptPanelModeToggle').click()""",
                    "!!document.querySelector('.area-offchain') && !!document.querySelector('.area-bch')")
                assert frame("""(() => {
                  const points=buildHistoricalStackedData(readFilters());
                  const at=h=>points.find(r=>Number(r.snapshot)===h);
                  return !document.querySelector('path[d*="NaN"]') && at(690000)?.fullOffchain===0
                    && at(700000)?.fullOffchain===797673858387 && at(780000)?.fullOffchain===512167690458
                    && at(980000)?.fullOffchain===2309446970933 && at(980000)?.fullBch===12912310470636
                    && points.length===state.historicalSeries.length
                    && points.every(p=>p.totalSupplySats===p.fullNever+p.fullInactive+p.fullActive+p.fullBch+p.fullOffchain+p.fullNonExposed);
                })()"""), "off-chain history"
                if args.capture:
                    image = cdp.command("Page.captureScreenshot", {"format":"png"})
                    args.output.with_name(profile+"-offchain.png").write_bytes(base64.b64decode(image["data"]))
                assert frame("""(async () => {
                  await resetDashboardToDefaults();
                  return !state.includeBch && !state.includeOffchain && !document.getElementById('includeOffchain').checked
                    && !document.getElementById('includeBch').checked && !errors.length;
                })()""")
                return metrics
            if args.bch:
                wait_for(lambda: frame("bchIndex.size>=51"), timeout=30, description="BCH aggregates")
                metrics["bch"] = frame("""(async () => {
                  const el = id => document.getElementById(id);
                  const toggle = el('includeBch');
                  const row = disclosureSnapshot(state.snapshotHeight, state.aggregatesRows);
                  const filters = readFilters();
                  const kpi = aggregateAllKpis(filters);
                  const read = id => el(id).textContent;
                  const before = read('kpiExposedSupply'), supply = read('kpiSupply');
                  const checks = {initial: !toggle.checked && !!row};
                  if (!row) return checks;
                  const [extra,outputs,groups] = disclosureSelection(row,filters);
                  toggle.click();
                  checks.on = read('kpiExposedSupply').startsWith(formatInt(Math.floor((kpi.exposed_supply_sats+extra)/1e8))+' BTC')
                    && read('kpiExposedUtxos') === formatInt(kpi.exposed_utxo_count+outputs)
                    && read('kpiExposedPubkeys') === formatInt(kpi.exposed_pubkey_count+groups)
                    && read('kpiSupply')===supply && !!document.querySelector('#kpiSupplyBreakdown .seg-bch')
                    && !el('bchScope').hidden && !el('bchLegend').hidden && !isDefaultFilterState();
                  checks.share = decodeShareState(new URL(buildShareableDashboardUrl()).searchParams.get("state")).bch === 1
                    && readPersistedFilters()?.includeBch === true;
                  const bars = buildScriptBarsData(filters, row);
                  checks.bars = bars.reduce((sum,b)=>sum+b.fullExposedBch, 0)===extra
                    && bars.every(b=>b.fullTotalSupplySats===b.fullExposedTotal+b.fullNonExposedSupplySats);
                  checks.activity = disclosureSelection(row,{...filters, spendActivities:['active']})[0]===0
                    && disclosureSelection(row,{...filters, spendActivities:['never_spent']})[0]===extra;
                  checks.restricted = !showDisclosures({...filters,topExposureAddressQuery:"example"}).some(Boolean) && el('bchScope').hidden;
                  showDisclosures(filters);
                  const cached = bchIndex;
                  const original = window.fetch;
                  window.fetch = async () => new Response('{"version":1,"rows":[]}');
                  try { await refreshBch(); } finally { window.fetch = original; }
                  checks.atomic = cached===bchIndex && read('kpiSupply')===supply;
                  toggle.click();
                  checks.off = read('kpiExposedSupply')===before && !document.querySelector('#kpiSupplyBreakdown .seg-bch');
                  return checks;
                })()""")
                print(profile, "BCH", metrics["bch"], flush=True)
                assert len(metrics["bch"]) >= 8 and all(metrics["bch"].values()), metrics["bch"]
                step("bchHistory", """document.getElementById('includeBch').click();
                    document.getElementById('scriptPanelModeToggle').click()""",
                    "!!document.querySelector('.historical-svg')")
                assert frame("""(() => {
                  const f=readFilters(), points = buildHistoricalStackedData(f);
                  const lookup = h => points.find(p=>Number(p.snapshot)===h);
                  return !!document.querySelector('.area-bch') && !document.querySelector('path[d*="NaN"]')
                    && lookup(470000)?.fullBch===0 && lookup(980000)?.fullBch===12912310470636
                    && points.length===state.historicalSeries.length
                    && points.every(p=>p.totalSupplySats===p.fullNever+p.fullInactive+p.fullActive+p.fullBch+p.fullNonExposed);
                })()"""), "BCH history"
                if args.capture:
                    image = cdp.command("Page.captureScreenshot", {"format": "png"})
                    args.output.with_name(profile+"-bch.png").write_bytes(base64.b64decode(image["data"]))
                assert frame("""(async () => {
                  await resetDashboardToDefaults();
                  return !state.includeBch && !document.getElementById('includeBch').checked && !errors.length;
                })()""")
                return metrics
            if args.search_trial or first:
                # Wait for initial marker checks outside each query timing window.
                time.sleep(2)
                cases = [
                    ("eight", ADDRESS[6:14]), ("repeat", ADDRESS[6:14]),
                    ("five", ADDRESS[6:11]), ("four", ADDRESS[6:10]),
                    ("three", "bc1"), ("two", "1k"), ("one", "z"),
                    ("label", "Bitfinex"), ("missing", "qqxyxyq9"),
                    ("full", ADDRESS),
                ]
                for name, fragment in cases:
                    if first and name != first:
                        continue
                    step(name, f"setInput('topExposureAddressSearch',{json.dumps(fragment)})",
                         """!explorer.pending && Array.isArray(explorer.result?.rows)
                            && document.querySelectorAll('.top-item').length===explorer.result.rows.length""")
                    match = frame("""({total:explorer.result.total,
                        visible:explorer.result.rows.map(row=>row.displayGroupIds),
                        labels:explorer.result.rows.map(row=>row.identity),
                        links:[...document.querySelectorAll('.top-item a.group-link')].map(a=>a.href)})""")
                    assert match["total"] >= len(match["visible"])
                    if name in ("eight", "repeat", "five", "full"):
                        assert any(url.endswith("/"+ADDRESS) for url in match["links"])
                    if name == "label":
                        assert "Bitfinex" in match["labels"]
                    metrics[name]["matches"] = match
                    clear()
                if any("/explore/v2-" in path for path, _ in server.paths):
                    if "repeat" in metrics:
                        assert metrics["repeat"]["bytes"] == 0
                    # A simple text search must never pull the large destination
                    # catalog or numeric table. Check the whole sequence.
                    assert not any(size >= 1_000_000 and ("/explore/" in path or "destinations-" in path)
                                   for path, size in server.paths)
                metrics["errors"] = frame("errors")
                metrics["requests"] = server.paths
                metrics["total"] = server.sent
                assert not metrics["errors"], metrics["errors"]
                return metrics
            if search("exact"):
                clear()
                search("repeat")
                clear()
            if not args.baseline:
                if args.regression:
                    initial_layout = layout()
                step("balance", "setInput('balanceFilterSlider',1667,'change')",
                     "document.getElementById('balanceFilterSliderValue').textContent.includes('7') && !!explorer.result?.summary")
                step("years", "setInput('inactiveThresholdSlider',3,'change')",
                     "!!explorer.result?.summary && readFilters().inactiveThresholdYears===3")
                if args.regression:
                    assert layout() == initial_layout, "thresholds moved dashboard controls"
                step("history", "document.getElementById('scriptPanelModeToggle').click()",
                     "!!document.querySelector('.historical-svg') && !document.getElementById('balanceFilterSlider').offsetWidth")
                if args.regression:
                    assert layout() == initial_layout, "history moved dashboard controls"
                    wait_for(lambda: frame("!!document.getElementById('historicalHoverTarget')"),
                             timeout=30, description="verified historical chart")
                    metrics["heightAxis"] = frame("""(() => {
                      const series = state.historicalSeries, tip = Number(series.at(-1).snapshot);
                      const heights = series.map(p => Number(p.snapshot));
                      const target = document.getElementById('historicalHoverTarget');
                      const rect = target.getBoundingClientRect();
                      const axis = document.querySelectorAll('.historical-axis')[1];
                      const left = axis.x1.baseVal.value, span = axis.x2.baseVal.value - left;
                      const check = h => {
                        const x = left + span * h / tip;
                        const clientX = rect.left + rect.width * (x-target.x.baseVal.value)/target.width.baseVal.value;
                        const e = new Event('mousemove');
                        Object.defineProperties(e,{clientX:{value:clientX},clientY:{value:rect.top+20}});
                        target.dispatchEvent(e);
                        const actual = Number(document.getElementById('historicalHoverLine').getAttribute('x1'));
                        const text = document.querySelector('#historicalHoverTooltip strong').textContent;
                        return Math.abs(x-actual)<0.01 && text.endsWith(formatInt(h));
                      };
                      const hit = [0,10000,500000,heights.at(-2),tip].every(check);
                      target.dispatchEvent(new Event('mouseleave'));
                      // Simulate two refreshes while history is closed and an old load arriving late.
                      const lastLoad = quantumHistoricalSeriesLoadSequence;
                      const prior = [...series.slice(0,-1), {...series.at(-1),snapshot:String(tip-1)}];
                      installQuantumHistory({historicalSeries:null,historicalEcoSeries:prior});
                      installQuantumHistory({historicalSeries:null,historicalEcoSeries:series});
                      const rejected = !installLoadedQuantumHistoricalSeries(prior,lastLoad);
                      const exact = state.historicalSeries === series && heights.length === Math.ceil(tip/10000)
                        && heights.slice(0,-1).every((h,i)=>h===(i+1)*10000);
                      return {tip, hit, exact, rejected};
                    })()""")
                    assert all(metrics["heightAxis"].values()), metrics["heightAxis"]
                    metrics["filterBands"] = frame("""(() => {
                      const initial = state.supplyDisplayMode;
                      const filters = {...readFilters(), balance:"ge100", scriptTypes:["All"], spendActivities:["all"]};
                      const path = selector => document.querySelector(".historical-svg").querySelector(selector);
                      // Each filled path traverses its upper edge then its lower edge in reverse.
                      const edge = (name, lower=false, full=false) => {
                        const el = path(".area-" + name + (full ? ".is-reference" : ":not(.is-reference)"));
                        const d = el.getAttribute("d").slice(2,-2).split(" L ");
                        return (lower ? d.slice(d.length/2).reverse() : d.slice(0,d.length/2)).join(" L ");
                      };
                      const checks = {};
                      try {
                        for (const mode of ["total","exposed","filtered"]) {
                          state.supplyDisplayMode = mode;
                          renderHistoricalStackedChart(filters);
                          const full = mode !== "filtered";
                          checks[mode] = edge("inactive",true) === edge("never",false,full)
                            && edge("active",true) === edge("inactive",false,full)
                            && Boolean(path(".area-total")) === (mode === "total")
                            && Boolean(path(".historical-area.is-reference")) === full;
                          const bottom = full ? edge("inactive",false,true) : edge("never",true);
                          renderHistoricalStackedChart({...filters, spendActivities:["active"]});
                          checks[mode+"ActiveOnly"] = edge("active",true) === bottom
                            && !path(".area-inactive:not(.is-reference), .area-never:not(.is-reference)");
                        }
                      } finally {
                        state.supplyDisplayMode = initial;
                        renderHistoricalStackedChart(readFilters());
                      }
                      return checks;
                    })()""")
                    assert all(metrics["filterBands"].values()), metrics["filterBands"]
                step("restore", "document.getElementById('scriptPanelModeToggle').click()",
                     "!!explorer.result?.summary && readFilters().inactiveThresholdYears===3 && readFilters().balanceThresholdBtc===7")
                if args.regression:
                    step("maxThresholds", "setInput('balanceFilterSlider',5000,'change');setInput('inactiveThresholdSlider',10,'change')",
                         "readFilters().balanceThresholdBtc===10000 && readFilters().inactiveThresholdYears===10 && !explorer.pending")
                    assert layout() == initial_layout, "maximum thresholds moved dashboard controls"
                step("defaults", "setInput('inactiveThresholdSlider',1,'change');setInput('balanceFilterSlider',0,'change')",
                     "document.querySelectorAll('.top-item').length===50")
                step("next", "document.getElementById('explorerNext').click()", "explorer.offset===50 && !explorer.pending")
                step("beyond100", "document.getElementById('explorerNext').click()", "explorer.offset===100 && !explorer.pending")
                assert frame("document.querySelectorAll('.top-item').length") == 50
                step("back", "document.getElementById('explorerPrevious').click()", "explorer.offset===50 && !explorer.pending")
                visit("warm")
                search("warmExact")
                clear()
                if args.broad:
                    cdp.command("Storage.clearDataForOrigin", {"origin": f"http://127.0.0.1:{server.server_port}",
                                                             "storageTypes": "cache_storage"})
                    visit("fresh")
                    step("substring", f"setInput('topExposureAddressSearch','{ADDRESS[2:-5]}')",
                         f"""[...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")
                    clear()
                    step("entity", """document.querySelector('.identity-check[value="All"]').click();
                         document.querySelector('.identity-check[value="Bitfinex"]').click()""",
                         """!explorer.pending && explorer.result?.total>0 &&
                            explorer.result.rows.every(row => row.identity === 'Bitfinex') &&
                            explorer.result.total === explorer.result.summary.kpi.exposed_pubkey_count""")
                    step("removeEntity", """document.querySelector('.identity-check[value="All"]').click()""",
                         """!explorer.pending && document.querySelectorAll('.top-item').length===50""")
                if args.short:
                    step("shortCatalog", f"setInput('topExposureAddressSearch','{ADDRESS[6:14]}')",
                         f"""[...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")
                    clear()
                if args.regression:
                    step("shortReplace", f"""setInput('topExposureAddressSearch','bc1');
                        setTimeout(()=>setInput('topExposureAddressSearch','{ADDRESS[6:14]}'),10)""",
                         f"""!explorer.pending && explorer.result?.total===1 &&
                            [...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")
                    clear()
                    step("prefix", "setInput('topExposureAddressSearch','bc1')",
                         "!explorer.pending && explorer.result?.total>100 && explorer.result.rows.length===50")
                    total = frame("explorer.result.total")
                    first_page = frame("explorer.result.rows.map(r=>JSON.stringify(r.displayGroupIds))")
                    step("prefixNext", "document.getElementById('explorerNext').click()",
                         "explorer.offset===50 && !explorer.pending && explorer.result.rows.length===50")
                    assert frame("explorer.result.total") == total
                    assert not set(first_page).intersection(frame("explorer.result.rows.map(r=>JSON.stringify(r.displayGroupIds))"))
                    clear()
                    # Exercise a fast query replacement, verified cache recovery, a
                    # mismatched candidate and an in-flight change before commit.
                    step("replace", """setInput('topExposureAddressSearch','missingaddress1234567890');
                        setTimeout(()=>setInput('topExposureAddressSearch','"""+ADDRESS+"""'),10)""",
                         f"""[...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")
                    snapshot = frame("state.snapshotHeight")
                    assert frame("""(async()=>{
                      const pub=await fetchQuantumPublishedGeneration();
                      window.testPrepare = () => prepareQuantumDataRefresh({signature:pub.signature,
                        fetchFresh:url=>fetch(url,{cache:'no-store'})});
                      const candidate = await testPrepare();
                      return validateQuantumDataRefresh(candidate) && commitQuantumDataRefresh(candidate)
                        && explorer.result?.total===1;
                    })()"""), frame("({why:quantumLastRefreshValidationReason,skip:quantumLastRefreshDeferredReason})")
                    server.bad_index = True
                    assert frame("""testPrepare().then(()=>false,()=>true)""")
                    assert frame("state.snapshotHeight=== '"+snapshot+"' && explorer.result?.total===1")
                    server.bad_index = False
                    assert frame("""(async()=>{
                      const candidate = await testPrepare();
                      setInput("topExposureAddressSearch","");
                      return commitQuantumDataRefresh(candidate)===false;
                    })()""")
                    clear()
                    assert frame("""(async()=>{
                      const cache = await caches.open('wsb-quantum-objects-1');
                      const keys = await cache.keys();
                      for (const key of keys) if(key.url.includes('/explore/')) await cache.put(key,new Response('corrupt'));
                      explorer.worker?.terminate();
                      explorer.worker=null;
                      return keys.length > 0 && keys.length <= 48;
                    })()""")
                    server.bad_part = True
                    frame(f"setInput('topExposureAddressSearch','{ADDRESS}')")
                    wait_for(lambda: frame("explorer.failed && !document.getElementById('explorerRetry').hidden"),
                             timeout=10, description="reject damaged cache and truncated network data")
                    server.bad_part = False
                    step("retry", "document.getElementById('explorerRetry').click()",
                         "explorer.result?.total===1 && !explorer.failed")
                    clear()
                    step("fixed", """setInput('snapshotFilter',state.availableSnapshots[1],'change')""",
                         """!isLatestSnapshotSelected() && !state.topExposuresLoading &&
                            document.getElementById('topExposureAddressSearch').disabled &&
                            !document.getElementById('balanceFilterSlider').offsetWidth""")
                    step("latest", """setInput('snapshotFilter',state.availableSnapshots[0],'change')""",
                         """isLatestSnapshotSelected() && !state.topExposuresLoading &&
                            !document.getElementById('topExposureAddressSearch').disabled &&
                            !!document.getElementById('balanceFilterSlider').offsetWidth""")
                    step("short", f"setInput('topExposureAddressSearch','{ADDRESS[4:15]}')",
                         f"""[...document.querySelectorAll('.top-item a.group-link')].some(a=>a.href.endsWith('/{ADDRESS}'))""")
                    assert frame("!document.querySelector('.top-item').textContent.includes('group-')")
                    assert frame("readFilters().balanceThresholdBtc===0")
                    clear()
                    step("mixed", """setInput('balanceFilterSlider',1667,'change');
                        setInput('inactiveThresholdSlider',3,'change');
                        for(const selector of ['.script-check[value="All"]','.script-check[value="P2PK"]',
                          '.script-check[value="P2PKH"]','.spend-check[value="all"]','.spend-check[value="inactive"]'])
                          document.querySelector(selector).click();""",
                         """!explorer.pending && explorer.result?.total>0 &&
                            explorer.result.total===explorer.result.summary.kpi.exposed_pubkey_count &&
                            explorer.result.rows.every(row=>row.spendActivity==='inactive' &&
                              row.scriptTypes.some(type=>['P2PK','P2PKH'].includes(type)))""")
                    assert frame("""(()=>{
                      const decoded=decodeShareState(new URL(buildShareableDashboardUrl()).searchParams.get("state"));
                      return !("r" in decoded) && decoded.bb===7 && decoded.iy===3 &&
                        String(decoded.h)===state.snapshotHeight;
                    })()""")
                    step("arrow", """document.getElementById("balanceFilterSlider").dispatchEvent(
                        new KeyboardEvent("keydown",{key:"ArrowRight",cancelable:true}));""",
                         "readFilters().balanceThresholdBtc===8 && !!explorer.result?.summary && !explorer.pending")
                    step("reset", "document.getElementById('resetDashboard').click()",
                         "readFilters().balanceThresholdBtc===0 && readFilters().inactiveThresholdYears===1 && !explorer.pending")
                    metrics["integrity"] = "passed"
            metrics["errors"] = frame("errors")
            metrics["requests"] = server.paths
            metrics["total"] = server.sent
            assert not metrics["errors"], metrics["errors"]
            return metrics
        except Exception:
            print("Recent requests", server.paths[-8:], flush=True)
            if "cdp" in locals():
                print(cdp.evaluate("document.getElementById('modal-embed')?.contentWindow?.errors"))
            raise
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)
            server.shutdown()
            server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("dist"))
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--regression", action="store_true")
    trials = parser.add_mutually_exclusive_group()
    trials.add_argument("--fresh-short", action="store_true", help="Use a separate fresh profile for each short query")
    trials.add_argument("--search-trial", action="store_true", help="Run an eight-character search first in a fresh profile, then check other query lengths")
    parser.add_argument("--short", action="store_true")
    parser.add_argument("--offchain", action="store_true", help="Check reserve proofs alone and together with BCH")
    parser.add_argument("--bch", action="store_true", help="Check optional BCH aggregates, history and reset")
    parser.add_argument("--capture", action="store_true")
    parser.add_argument("--broad", action="store_true")
    parser.add_argument("--profiles", nargs="+", choices=list(PROFILES), default=["desktop"])
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    for _ in range(args.runs):
        for profile in args.profiles:
            for first in (("one", "two", "three", "four", "label") if args.fresh_short else (None,)):
                results.append(run(args, profile, first))
                args.output.write_text(json.dumps(results, indent=2)+"\n")


if __name__ == "__main__":
    main()
