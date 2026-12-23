(function () {
  const THEME_KEY = "quantum-research-dashboard-theme";
  function applyTheme(value) {
    document.documentElement.dataset.theme = value === "light" ? "light" : "dark";
    document.dispatchEvent(new CustomEvent("dashboard-theme-change"));
  }
  try { applyTheme(localStorage.getItem(THEME_KEY)); } catch (_) { applyTheme("dark"); }
  window.addEventListener("storage", (event) => { if (event.key === THEME_KEY) applyTheme(event.newValue); });
  window.addEventListener("message", (event) => { if (event.data?.type === "quantum-dashboard-theme") applyTheme(event.data.theme); });
}());

window.WSBDailyHistoryDashboard = function (config) {
  "use strict";
  const C = window.WSBDashboardComponents, E = window.WSBDashboardExport;
  const B = window.WSBDashboardExportBranding, Chart = config.chart;
  const STORAGE = config.storageKey, SPEEDS = [0.5, 1, 2, 4];
  const blockTimeline = config.timeline === "blocks";
  const markerUrl = Chart.MARKER || "../../assets/daily_price_metadata.json";
  const markerSignature = (marker) => blockTimeline ? marker.signature : marker?.artifact?.sha256;
  const olderHistory = (candidate) => rows.length && (candidate.rows.at(-1).height < rows.at(-1).height ||
    (!blockTimeline && candidate.rows.at(-1).time < rows.at(-1).time));
  const $ = (id) => document.getElementById(id);
  const canvas = $("dashboardCanvas"), loader = $("chartLoader"), status = $("dashboardStatus");
  const tooltip = window.WSBDashboardChartTooltip.create(canvas);
  function clearHover() { hover = null; tooltip.hide(); }
  const saved = (() => { try { return JSON.parse(localStorage.getItem(STORAGE) || "{}"); } catch (_) { return {}; } })();
  const initial = C.readShareState() || saved;
  const validOrientation = (value) => ["landscape", "portrait", "square"].includes(value) ? value : "landscape";
  const validQuality = (value) => ["720", "1080", "1440", "2160"].includes(String(value)) ? String(value) : "720";
  const validSpeed = (value) => SPEEDS.includes(Number(value)) ? Number(value) : 1;
  let rows = [], index = 0, startIndex = 0, tracksLatest = true, playing = false, timer = null;
  let speed = validSpeed(initial.speed), playbackTarget = null, exporting = false, cancelExport = false;
  let previousReset = null, undoTimer = null, refreshSequence = 0, drag = null;
  let hover = null;
  let selectedHeight = Number.isInteger(initial.selectedHeight) && initial.selectedHeight >= 0 ? initial.selectedHeight : null;
  let publishedAt = null, spotFeed = null, livePaintTimer = null;
  function usesLivePrice() { return tracksLatest && !playing && playbackTarget === null && index === rows.length - 1; }
  function selectedQuote() { return usesLivePrice() ? spotFeed?.newerThan(publishedAt) : null; }
  // Blocks are infrequent. Paint the chart and KPI together immediately,
  // even if the quote timer is still coalescing price ticks.
  function presentLiveBlock() {
    if (!document.hidden && !exporting && !drag && usesLivePrice()) render();
  }
  const blocks = config.createLiveBlocks?.({ onChange: presentLiveBlock });
  function selectedRows(quote) {
    const priced = Chart.withLiveQuote(rows, quote);
    return blocks && usesLivePrice() ? blocks.project(priced) : priced;
  }
  function presentLivePrice() {
    if (document.hidden || exporting || drag || !usesLivePrice() || livePaintTimer) return;
    livePaintTimer = setTimeout(() => { livePaintTimer = null; if (!exporting && !drag) render(); }, 250);
  }
  function theme() { return document.documentElement.dataset.theme === "light" ? "light" : "dark"; }
  function isIso(value) { return /^\d{4}-\d{2}-\d{2}$/.test(String(value)) && Number.isFinite(Date.parse(`${value}T00:00:00Z`)); }
  const downloads = C.createDownloadSettingsController({
    defaults: { orientation: "landscape", quality: "720", exportSpeed: "1", exportTheme: theme(), endHold: true },
    initial,
    normalize: (s) => ({ orientation: validOrientation(s.orientation), quality: validQuality(s.quality),
      exportSpeed: String(validSpeed(s.exportSpeed)), exportTheme: ["light", "dark"].includes(s.exportTheme) ? s.exportTheme : theme(), endHold: s.endHold !== false }),
    groups: { orientation: $("exportOrientation"), quality: $("exportQuality"), exportSpeed: $("exportSpeed"), exportTheme: $("exportTheme") },
    checkboxes: { endHold: $("downloadEndFrameHoldToggle") },
  });
  downloads.writeControls();
  const range = C.createIndexDateRangeController({ getRows: () => rows, getDate: (row) => row.iso });
  const timeApi = window.WSBDashboardTime;
  const updatedChip = C.createUpdatedTimeZoneChipController({
    getTimeZone: () => timeApi?.getPreferredTimeZone?.() || "UTC",
    setTimeZone: (value) => timeApi?.setPreferredTimeZone?.(value) || value || "UTC",
    onChange: () => syncKpis(),
  });
  function viewState() {
    return { startDate: rows[startIndex]?.iso || "first", date: tracksLatest ? "latest" : rows[index]?.iso || "latest",
      ...(blockTimeline ? { height: tracksLatest ? "latest" : index, pausedHeight: playbackTarget } : {}),
      ...(config.blockSearch ? { selectedHeight } : {}),
      speed: String(speed), ...downloads.getSettings(), pausedTarget: playbackTarget === null ? null : rows[playbackTarget]?.iso };
  }
  function isDefault() {
    const s = viewState();
    return (!config.blockSearch || selectedHeight === null) && s.startDate === (rows[0]?.iso || "first") && s.date === "latest" && s.orientation === "landscape" && s.quality === "720" && s.speed === "1" && s.exportSpeed === "1" && s.exportTheme === theme() && s.endHold;
  }
  function persist() {
    try { localStorage.setItem(STORAGE, JSON.stringify(viewState())); } catch (_) {}
    runtime.actions.syncResetState({ isUndo: !!previousReset, disabled: exporting || (!previousReset && isDefault()) });
  }
  const runtime = window.WSBDashboardComponents.initDashboardRuntime({ manifest: window.WSBDashboardManifest,
    copyButton: $("copyDashboardLink"), resetButton: $("resetDashboard"),
    getShareUrl: () => C.buildShareUrl({ slug: config.slug, state: viewState() }),
    onReset: () => {
      if (!rows.length || exporting) return;
      clearTimeout(undoTimer);
      if (previousReset) { const restore = previousReset; previousReset = null; applySettings(restore); }
      else {
        previousReset = viewState(); applySettings({ startDate: "first", date: "latest" });
        undoTimer = setTimeout(() => { previousReset = null; persist(); }, 8000);
      }
      persist();
    },
  });
  function installSelection(value) {
    tracksLatest = !isIso(value.date);
    index = tracksLatest ? rows.length - 1 : Chart.latestIndexAtDate(rows, value.date);
    if (blockTimeline && Number.isInteger(value.height)) {
      index = Math.max(0, Math.min(rows.length - 1, value.height)); tracksLatest = false;
    }
    startIndex = config.editableStart && isIso(value.startDate)
      ? Math.min(index, Chart.latestIndexAtDate(rows, value.startDate)) : 0;
    playbackTarget = isIso(value.pausedTarget) ? Math.max(index, Chart.latestIndexAtDate(rows, value.pausedTarget)) : null;
    if (blockTimeline && Number.isInteger(value.pausedHeight)) playbackTarget = Math.max(index, Math.min(rows.length - 1, value.pausedHeight));
    if (config.blockSearch) selectedHeight = Number.isInteger(value.selectedHeight) && value.selectedHeight >= 0 && value.selectedHeight < rows.length ? value.selectedHeight : null;
  }
  function applySettings(value) {
    pausePlayback(); speed = validSpeed(value.speed); downloads.setSettings(value); installSelection(value); render(); persist();
  }
  function dateLabel(iso) { const [y, m, d] = iso.split("-"); return `${Number(m)}/${Number(d)}/${y.slice(2)}`; }
  function syncKpis() {
    if (!rows.length) return;
    const quote = selectedQuote(), row = selectedRows(quote)[index], s = Chart.summary(row), max = rows.length - 1;
    const live = quote && spotFeed.isLive(quote);
    updatedChip?.setUpdated(quote ? new Date(quote.at).toISOString() : row.timestamp.replace(" ", "T") + "Z", { includeHeight: true, height: row.height });
    const sourceDescription = blockTimeline ? `Published block ${row.height.toLocaleString("en-US")} at ${row.timestamp} UTC.` : quote ? `${live ? "Live" : "Retained"} ${quote.source} BTC/USD quote at ${new Date(quote.at).toISOString()}.`
      : `Published daily BTC/USD price for ${row.iso}.`;
    if ($("priceLiveStatus")) {
      $("priceLiveStatus").dataset.kind = quote ? (live ? "live" : "retained") : "published";
      $("priceLiveStatus").setAttribute("aria-label", sourceDescription);
      $("priceChip").title = sourceDescription;
    }
    $("chipUpdated").title = row.blockSource
      ? `${sourceDescription} ${row.blockSource} ${s.height} mined at ${new Date(row.minedAt).toISOString()}.${config.blockNote ? " " + config.blockNote : ""}`
      : `${sourceDescription} Block height and historical observations are from the publication at ${row.timestamp} UTC.`;
    for (const [id, value] of config.kpis(s)) $(id).textContent = value;
    if (config.blockSearch) {
      if (document.activeElement !== $("blockSearchInput")) $("blockSearchInput").value = selectedHeight === null ? "" : selectedHeight.toLocaleString("en-US");
      $("blockSearchPill").classList.toggle("has-value", selectedHeight !== null || !!$("blockSearchInput").value);
    }
    for (const [which, at] of [["start", startIndex], ["end", index]]) {
      const input = $(which + "DateInput"), button = $(which + "DateBtn");
      input.value = rows[at].iso; input.min = rows[which === "end" ? startIndex : 0].iso; input.max = rows[which === "start" ? index : max].iso;
      button.querySelector("span").textContent = dateLabel(rows[at].iso); button.querySelector("span").classList.remove("date-range-btn-placeholder"); button.querySelector("span").removeAttribute("aria-hidden");
      button.title = Chart.summary(rows[at]).date;
      const slider = $(which === "start" ? "dateRangeStartSlider" : "dateRangeEndSlider");
      if (slider) { slider.min = 0; slider.max = max; slider.value = at; slider.setAttribute("aria-valuetext", blockTimeline ? `Block ${at}, ${rows[at].iso}` : rows[at].iso); }
    }
    const percent = (i) => `${range.indexPercent(i)}%`;
    $("dateRangeSliderWrap").style.setProperty("--slider-start", percent(startIndex));
    $("dateRangeSliderWrap").style.setProperty("--slider-end", percent(index));
    $("dateRangeSelection").classList.toggle("active", playbackTarget !== null && index < playbackTarget);
    $("dateRangeSelection").style.left = percent(index);
    $("dateRangeSelection").style.right = `calc(100% - ${percent(playbackTarget ?? index)})`;
    if (document.activeElement !== $("rangeDaysInput")) $("rangeDaysInput").value = (index - startIndex + 1).toLocaleString("en-US");
    $("playPause").disabled = playing || exporting;
    $("pausePlayback").disabled = !playing || exporting;
    $("stopPlayback").disabled = playbackTarget === null || exporting;
    $("playPause").classList.toggle("is-playing", playing); $("playPause").setAttribute("aria-pressed", String(playing));
    $("pausePlayback").classList.toggle("is-paused", playbackTarget !== null && !playing);
    $("playbackSpeed").textContent = `${speed}x`;
    document.querySelectorAll("[data-range-preset]").forEach((b) => { const active = b.dataset.rangePreset === "full" && index === rows.length - 1; b.classList.toggle("is-active", active); b.setAttribute("aria-pressed", String(active)); });
    canvas.setAttribute("aria-label", config.description(s));
    runtime.actions.syncResetState({ isUndo: !!previousReset, disabled: exporting || (!previousReset && isDefault()) });
    syncEstimate();
  }
  function draw() {
    if (!rows.length || !canvas.isConnected || document.hidden || (blocks && exporting)) return;
    const rect = canvas.getBoundingClientRect(), dpr = Math.max(1, window.devicePixelRatio || 1);
    const width = Math.max(1, Math.round(rect.width)), height = Math.max(1, Math.round(rect.height));
    canvas.width = Math.round(width * dpr); canvas.height = Math.round(height * dpr);
    const ctx = canvas.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const inspection = Chart.render(ctx, width, height, selectedRows(selectedQuote()), index, { theme: theme(), startIndex,
      selectedHeight: config.blockSearch && !playing && !drag && !exporting ? selectedHeight : null,
      hover: playing || drag || exporting || config.blockSearch ? null : hover });
    tooltip.show(inspection, inspection?.pointer || hover);
    C.setChartLoaderVisible(loader, false);
  }
  function render() { if (rows.length) { syncKpis(); draw(); } }
  function select(next, follow = false) {
    if (!rows.length) return;
    clearHover();
    index = Math.max(startIndex, Math.min(rows.length - 1, next)); tracksLatest = follow || (playbackTarget === null && index === rows.length - 1);
    previousReset = null; render(); persist();
  }
  function setRange(start, end, preset = "") {
    if (!rows.length || exporting) return;
    pausePlayback(); playbackTarget = null;
    startIndex = config.editableStart ? Math.max(0, Math.min(rows.length - 1, end, start)) : 0;
    select(Math.max(startIndex, end));
  }
  function pausePlayback() { playing = false; if (timer) clearInterval(timer); timer = null; syncKpis(); }
  function stopPlayback() { const end = playbackTarget; pausePlayback(); playbackTarget = null; if (end !== null) select(end); }
  function setExpanded(expanded) {
    document.body.classList.toggle(config.expandedClass, !!expanded);
    document.body.classList.toggle("daily-history-dashboard-expanded", !!expanded);
    $("expandDashboard").classList.toggle("is-expanded", !!expanded);
    $("expandDashboard").setAttribute("aria-pressed", String(!!expanded));
    $("expandDashboard").setAttribute("aria-label", expanded ? "Shrink video layout" : "Expand video layout");
    try { window.parent?.postMessage({ type: config.expandedMessage, expanded: !!expanded }, window.location.origin); } catch (_) {}
    requestAnimationFrame(draw);
  }
  function play() {
    if (exporting || !rows.length || playing) return;
    if (playbackTarget === null) { playbackTarget = index; index = startIndex; }
    if (index >= playbackTarget) index = startIndex;
    clearHover(); playing = true; tracksLatest = false; render();
    timer = setInterval(() => {
      if (document.hidden) return;
      if (index >= playbackTarget) { pausePlayback(); persist(); return; }
      select(Math.min(playbackTarget, index + Math.max(1, Math.round(speed * (blockTimeline ? 144 : 7)))));
    }, blockTimeline ? 1000 / E.VIDEO_FPS : 80);
  }
  async function prepareHistory() {
    const fetchFresh = async (url) => { const response = await fetch(url, { cache: "no-store" }); if (!response.ok) throw new Error(`History request returned HTTP ${response.status}.`); return response; };
    const candidate = await Chart.prepareCandidate(fetchFresh);
    const recheck = await (await fetchFresh(markerUrl)).json();
    if (markerSignature(recheck) !== candidate.signature) throw new Error("A newer publication arrived during refresh.");
    return candidate;
  }
  async function refresh() {
    if (exporting || drag) return;
    const sequence = ++refreshSequence;
    try {
      const candidate = await prepareHistory();
      if (sequence !== refreshSequence || exporting || drag) return;
      if (olderHistory(candidate)) throw new Error("New history is older than the displayed version.");
      const selection = rows.length ? viewState() : initial;
      rows = candidate.rows; publishedAt = candidate.publishedAt; installSelection(selection); status.textContent = ""; render();
    } catch (error) {
      if (sequence !== refreshSequence) return;
      status.textContent = rows.length ? `Update unavailable; showing the last complete history. ${error.message}` : `Could not load history: ${error.message}`;
      C.setChartLoaderVisible(loader, false);
    }
  }
  const pickers = window.WSBDashboardComponents.bindDateRangePickers({ isDisabled: () => !rows.length || exporting, onSelect: (which, iso) => {
    if ((which === "start" && !config.editableStart) || !isIso(iso)) return;
    const at = Chart.latestIndexAtDate(rows, iso); setRange(which === "start" ? at : startIndex, which === "end" ? at : index);
  } });
  if (config.editableCount) $("rangeDaysInput").addEventListener("change", () => {
    const raw = $("rangeDaysInput").value.replaceAll(",", "").trim(), count = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isInteger(count) || count < 1 || count > rows.length) {
      status.textContent = `Enter a block count from 1 to ${rows.length.toLocaleString("en-US")}.`;
      $("rangeDaysInput").value = (index + 1).toLocaleString("en-US"); return;
    }
    status.textContent = ""; setRange(0, count - 1);
  });
  if (config.blockSearch) {
    function searchBlock() {
      if (!rows.length || exporting) return;
      const input = $("blockSearchInput"), raw = input.value.replaceAll(",", "").trim(), height = Number(raw);
      if (raw && (!/^\d+$/.test(raw) || !Number.isInteger(height) || height < 0 || height >= rows.length)) {
        input.setAttribute("aria-invalid", "true");
        status.textContent = `Enter a block height from 0 to ${(rows.length - 1).toLocaleString("en-US")}.`; return;
      }
      input.removeAttribute("aria-invalid"); status.textContent = ""; pausePlayback(); playbackTarget = null;
      selectedHeight = raw ? height : null; previousReset = null;
      if (selectedHeight !== null && selectedHeight > index) index = selectedHeight;
      render(); persist();
      if (selectedHeight !== null) {
        Chart.revealSelection?.(canvas, rows, selectedHeight); draw();
      }
    }
    $("blockSearchTarget").addEventListener("click", searchBlock);
    $("blockSearchInput").addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); searchBlock(); }
      if (event.key === "Escape") { event.preventDefault(); $("blockSearchInput").value = ""; searchBlock(); }
    });
    $("blockSearchInput").addEventListener("input", () => $("blockSearchPill").classList.toggle("has-value", !!$("blockSearchInput").value));
    $("blockSearchClear").addEventListener("click", () => { $("blockSearchInput").value = ""; searchBlock(); $("blockSearchInput").focus(); });
  }
  $("rangeButtons").addEventListener("click", (event) => {
    const preset = event.target.closest("[data-range-preset]")?.dataset.rangePreset;
    if (!preset || !rows.length || exporting) return;
    if (preset === "full") { setRange(0, rows.length - 1, preset); return; }
    const end = rows[index], date = new Date(end.time);
    if (preset === "ytd") date.setUTCMonth(0, 1); else date.setUTCFullYear(date.getUTCFullYear() - Number(preset.slice(0, -1)));
    setRange(Math.max(0, Chart.latestIndexAtDate(rows, date.toISOString().slice(0, 10))), index, preset);
  });
  if (config.editableStart) $("dateRangeStartSlider").addEventListener("input", () => setRange(Number($("dateRangeStartSlider").value), index));
  $("dateRangeEndSlider").addEventListener("input", () => { const next = Number($("dateRangeEndSlider").value); if (playbackTarget !== null) { pausePlayback(); select(Math.min(playbackTarget, next)); } else setRange(startIndex, Math.max(startIndex, next)); });
  const track = $("dateRangeSliderWrap");
  track.addEventListener("pointerdown", (event) => {
    if (!rows.length || exporting || event.button !== 0) return;
    const at = range.indexFromPointer(event.clientX, track);
    let mode = "end";
    if (config.editableStart) {
      const bounds = track.getBoundingClientRect(), pointer = event.clientX - bounds.left;
      const startX = range.indexPercent(startIndex) / 100 * bounds.width;
      const endX = range.indexPercent(index) / 100 * bounds.width;
      if (Math.abs(pointer - startX) <= 12 && Math.abs(pointer - startX) < Math.abs(pointer - endX)) mode = "start";
      else if (playbackTarget === null && pointer > startX + 12 && pointer < endX - 12) mode = "range";
      else if (pointer < startX) mode = "start";
      if (mode !== "range") $(mode === "start" ? "dateRangeStartSlider" : "dateRangeEndSlider").focus({ preventScroll: true });
    }
    clearHover(); draw();
    drag = { mode, start: startIndex, end: index, at, pointerId: event.pointerId }; pausePlayback();
    track.setPointerCapture(event.pointerId); event.preventDefault();
  });
  track.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const at = range.indexFromPointer(event.clientX, track); event.preventDefault();
    if (drag.mode === "start") setRange(Math.min(index, at), index);
    else if (drag.mode === "range") {
      const delta = Math.max(-drag.start, Math.min(rows.length - 1 - drag.end, at - drag.at));
      setRange(drag.start + delta, drag.end + delta);
    } else if (playbackTarget !== null) select(Math.min(playbackTarget, at));
    else setRange(startIndex, Math.max(startIndex, at));
  });
  const endDrag = (event) => { if (drag?.pointerId === event.pointerId) { drag = null; if (track.hasPointerCapture(event.pointerId)) track.releasePointerCapture(event.pointerId); if (blocks) presentLiveBlock(); } };
  track.addEventListener("pointerup", endDrag); track.addEventListener("pointercancel", endDrag);
  $("playPause").addEventListener("click", play); $("pausePlayback").addEventListener("click", () => { pausePlayback(); persist(); }); $("stopPlayback").addEventListener("click", stopPlayback);
  $("playbackSpeed").addEventListener("click", () => { speed = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]; previousReset = null; syncKpis(); persist(); });
  $("expandDashboard").addEventListener("click", () => setExpanded(!document.body.classList.contains(config.expandedClass)));
  function setMenu(open, focus = false) { C.setFloatingMenuOpen({ menu: $("dateRangeSettingsMenu"), button: $("dateRangeSettingsBtn") }, open); if (!open && focus) $("dateRangeSettingsBtn").focus(); }
  $("dateRangeSettingsBtn").addEventListener("click", () => setMenu(!$("dateRangeSettingsMenu").classList.contains("open")));
  $("dateRangeSettingsMenu").addEventListener("click", (event) => {
    const button = event.target.closest(".download-setting-option");
    if (button) { C.setButtonGroupValue(button.parentElement, button.dataset.value); downloads.save(); previousReset = null; syncEstimate(); persist(); }
  });
  $("downloadEndFrameHoldToggle").addEventListener("change", () => { downloads.save(); previousReset = null; syncEstimate(); persist(); });
  document.addEventListener("click", (event) => { if (!$("dateRangeDownloadSettings").contains(event.target)) setMenu(false); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && $("dateRangeSettingsMenu").classList.contains("open")) { event.preventDefault(); event.stopImmediatePropagation(); setMenu(false, true); } }, true);
  C.bindPlaybackKeyboardShortcuts({ isPlaybackActive: () => playing, isInactiveArrowActive: () => true,
    isEscapeActive: () => playing || exporting || document.body.classList.contains(config.expandedClass),
    isTextEntry: (element) => !!element?.closest?.("input, select, textarea, button, .date-picker-popup") || !!element?.isContentEditable,
    onSpace: () => playing ? pausePlayback() : play(), onArrow: (direction) => { pausePlayback(); select(index + direction); },
    onInactiveArrow: (direction) => select(index + direction), onEscape: () => { if (exporting) { cancelExport = true; $("downloadVideo").classList.add("is-canceling"); } else if (document.body.classList.contains(config.expandedClass)) setExpanded(false); else pausePlayback(); } });
  function exportSettings(quality) { const s = downloads.getSettings(); return { ...s, quality, theme: s.exportTheme }; }
  function frameIndices(source, target, first, settings) {
    if (Chart.frameIndices) return Chart.frameIndices(source, target, first, settings);
    const milestones = [...(Chart.exportMilestones?.(source) || [])];
    for (let epoch = 1; epoch <= 6; epoch++) milestones.push(source.findIndex((row) => row.height >= epoch * 210000));
    return E.buildDailyFrameIndices(first, target, {
      speed: settings.exportSpeed, endFrameHold: settings.endHold, milestones,
    });
  }
  function syncEstimate() {
    if (!rows.length) return;
    const settings = exportSettings(downloads.getSettings().quality), frames = frameIndices(rows, index, startIndex, settings);
    const estimate = window.WSBDashboardExport.estimateDownload(settings, { frameCount: frames.length, uniqueFrameCount: new Set(frames).size, outputFps: E.VIDEO_FPS });
    $("downloadEstimateSize").textContent = estimate.sizeText; $("downloadEstimateLength").textContent = estimate.lengthText; $("downloadEstimateTime").textContent = estimate.timeText;
  }
  function renderExport(ctx, width, height, source, frame, settings) { Chart.render(ctx, width, height, source, frame, { theme: settings.theme, export: true, exportKind: settings.exportKind, branded: true, startIndex: settings.startIndex }); }
  function lockControls(locked) {
    document.querySelectorAll('.date-range-panel button, .date-range-panel input').forEach((el) => { if (el.id !== "downloadVideo") el.disabled = locked; });
    $("copyDashboardLink").disabled = locked; $("updatedTimeZoneDropdownTrigger").disabled = locked;
    if (config.blockSearch) for (const id of ["blockSearchInput", "blockSearchTarget", "blockSearchClear"]) $(id).disabled = locked;
    $("startDateBtn").disabled = locked || !config.editableStart;
    $("startDateInput").disabled = locked || !config.editableStart;
    if (!locked) syncKpis();
  }
  async function runExport(kind) {
    if (!rows.length || exporting) { if (exporting) { cancelExport = true; $("downloadVideo").classList.add("is-canceling"); } return; }
    clearHover(); draw();
    // Export eligibility follows the selected endpoint, including an explicitly
    // selected or paused latest date. Interactive playback keeps its own policy.
    let allowLive = !blockTimeline && index === rows.length - 1;
    const followLatest = tracksLatest && playbackTarget === null;
    pausePlayback(); exporting = true; cancelExport = false; setMenu(false); pickers?.startPicker.closePopup(); pickers?.endPicker.closePopup();
    let source = rows.slice(), frame = index, exportPublishedAt = publishedAt;
    const settings = { ...exportSettings(kind === "png" ? "2160" : downloads.getSettings().quality), startIndex, exportKind: kind };
    const exportStartDate = rows[startIndex].iso;
    const exportEndDate = rows[index].iso;
    const { width, height } = E.getDimensions(settings), output = document.createElement("canvas"); output.width = width; output.height = height;
    lockControls(true);
    if (kind === "video") E.renderProgress($("downloadVideo"), 0);
    else { $("downloadVideo").textContent = "×"; $("downloadVideo").setAttribute("aria-label", "Cancel export"); }
    status.textContent = "";
    try {
      await B.ready();
      if (cancelExport) return;
      if (config.refreshExportHistory && allowLive) {
        try {
          const candidate = await prepareHistory();
          if (olderHistory(candidate)) throw new Error("New history is older than the displayed version.");
          source = candidate.rows; exportPublishedAt = candidate.publishedAt;
          frame = followLatest ? source.length - 1 : Chart.latestIndexAtDate(source, exportEndDate);
          allowLive = frame === source.length - 1;
          if (config.editableStart) settings.startIndex = Math.min(frame, Chart.latestIndexAtDate(source, exportStartDate));
        } catch (error) {
          status.textContent = `Update unavailable; exporting the last complete history. ${error.message}`;
        }
        if (cancelExport) return;
      }
      async function captureRows() {
        if (!allowLive) return source;
        // Freeze both independently refreshed inputs for this endpoint and its hold.
        await Promise.allSettled([spotFeed?.refresh?.(), blocks?.refresh()]);
        const priced = Chart.withLiveQuote(source, spotFeed?.newerThan(exportPublishedAt));
        return blocks ? blocks.project(priced) : priced;
      }
      if (kind === "png") {
        const imageRows = await captureRows();
        if (cancelExport) return;
        renderExport(output.getContext("2d"), width, height, imageRows, frame, settings);
        await E.downloadPng(output, `${config.slug}_${source[frame].iso}.png`);
      }
      else {
        const frames = frameIndices(source, frame, settings.startIndex, settings);
        const openingFrames = settings.endHold ? E.VIDEO_FPS : 0;
        // Even a one-date video has separate opening and final snapshots.
        const finalMotionStart = Math.max(openingFrames,
          frames.findLastIndex((index) => index !== frame) + 1);
        let openingSource = null, finalSource = null;
        const blob = await E.encodeVideo({ canvas: output, width, height, fps: E.VIDEO_FPS, settings, frames, title: config.title, isCanceled: () => cancelExport,
          renderFrame: async (frameIndex, targetCanvas, position) => {
            let frameSource = source;
            if (position < openingFrames) frameSource = openingSource || (openingSource = await captureRows());
            else if (position >= finalMotionStart) frameSource = finalSource || (finalSource = await captureRows());
            if (!cancelExport) renderExport(targetCanvas.getContext("2d"), width, height, frameSource, frameIndex, settings);
          },
          onProgress: (fraction) => E.renderProgress($("downloadVideo"), fraction) });
        if (!cancelExport) {
          if (!blob) throw new Error("This browser cannot encode the selected video size.");
          const url = URL.createObjectURL(blob), a = document.createElement("a"); a.href = url; a.download = `${config.slug}_${source[frame].iso}.${E.videoExtension(blob)}`;
          document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
        }
      }
    } catch (error) { status.textContent = `Export failed: ${error.message}`; }
    finally { exporting = false; cancelExport = false; $("downloadVideo").classList.remove("is-exporting", "is-canceling"); $("downloadVideo").title = "Download animation"; $("downloadVideo").textContent = "↓"; $("downloadVideo").setAttribute("aria-label", "Download date range animation"); lockControls(false); persist(); if (blocks) presentLiveBlock(); }
  }
  $("downloadImage").addEventListener("click", () => runExport("png")); $("downloadVideo").addEventListener("click", () => runExport("video")); $("downloadSettingsDownloadBtn").addEventListener("click", () => runExport("video"));
  canvas.addEventListener("pointermove", (event) => {
    if (config.blockSearch) return;
    if (playing || exporting || drag || event.buttons || event.pointerType === "touch") { clearHover(); draw(); return; }
    const rect = canvas.getBoundingClientRect(); hover = { x: event.clientX - rect.left, y: event.clientY - rect.top }; draw();
  });
  for (const type of ["pointerleave", "pointercancel", "pointerdown"]) canvas.addEventListener(type, () => { if (!config.blockSearch) { clearHover(); draw(); } });
  document.addEventListener("scroll", () => { if (config.blockSearch && selectedHeight !== null) draw(); else if (hover) { clearHover(); draw(); } }, true);
  new ResizeObserver(() => { clearHover(); draw(); }).observe(canvas.parentElement);
  new MutationObserver(draw).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { if (blocks && !exporting) render(); else draw(); refresh(); } });
  spotFeed = window.WSBBitcoinSpotPrice?.create({ onQuote: presentLivePrice });
  spotFeed?.start();
  blocks?.start();
  window.addEventListener("pageshow", () => { spotFeed?.start(); blocks?.start(); presentLivePrice(); });
  window.addEventListener("pagehide", () => { blocks?.stop(); spotFeed?.stop(); clearTimeout(livePaintTimer); livePaintTimer = null; if (document.body.classList.contains(config.expandedClass)) setExpanded(false); });
  refresh().then(() => window.WSBWebappDataAutoRefresh.register({
    prepare: (context) => Chart.prepareCandidate(context.fetchFresh),
    commit: (candidate) => {
      if (exporting || drag) return false;
      if (olderHistory(candidate)) throw new Error("New history is older than the displayed version.");
      const selection = rows.length ? viewState() : initial;
      rows = candidate.rows; publishedAt = candidate.publishedAt; installSelection(selection);
      status.textContent = ""; render(); return true;
    },
    onError: (error) => { status.textContent = `Update unavailable; showing the last complete history. ${error.message}`; },
  }));
  return { getState: () => ({ index, startIndex, rows: rows.length, date: rows[index]?.iso, playing, exporting,
    ...(config.blockSearch ? { selectedHeight } : {}) }), refresh };
};
