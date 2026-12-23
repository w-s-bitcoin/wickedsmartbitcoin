(function () {
  const DASHBOARD_COMPONENTS = window.WSBDashboardComponents || {};
  const DASHBOARD_TIME = window.WSBDashboardTime || null;
  const CHARTING = window.WSBDashboardCharting;
  const STORAGE_KEY = "days_since_ath_dashboard_state_v1";
  const DOWNLOAD_SETTINGS_KEY = "days_since_ath_download_settings_v1";
  const THEME_KEY = "quantum-research-dashboard-theme";
  const DATA_URL = "../../assets/daily_price.csv";
  const PUBLICATION_URL = "../../assets/daily_price_metadata.json";
  const ATH_LIVE = window.WSBAthLivePrice;
  const PRICE_FALLBACK = 0.0001;
  const EXPORT_SERIF_URL = new URL("../shared/export_assets/DejaVuSerif.ttf", document.currentScript.src);
  let exportSerifReady;
  const SPEEDS = [0.5, 1, 2, 4];
  const DATE_RANGE_EXPORT_VIDEO_FPS = window.WSBDashboardExport.VIDEO_FPS;
  const DEFAULT_RANGE_PLAYBACK_FPS = 60;
  const DATE_RANGE_EXPORT_START_HOLD_SECONDS = 1;
  const DATE_RANGE_EXPORT_END_HOLD_SECONDS = 3;
  const DATE_RANGE_PLAYBACK_FPS_OPTIONS = [30, 60, 120, 240];
  const DEFAULT_DOWNLOAD_SETTINGS = {
    chartMode: "both",
    quality: "720",
    orientation: "landscape",
    theme: "",
    fps: String(DEFAULT_RANGE_PLAYBACK_FPS),
    leftScale: "log",
    rightScale: "linear",
    endFrameHold: true,
  };
  const EXPORT_THEME_PALETTES = {
    dark: {
      "--bg": "#000000",
      "--panel": "#000000",
      "--fg": "#e5e7eb",
      "--muted": "#95a6ae",
      "--accent": "#ff9900",
      "--green": "#35c779",
      "--line": "#242424",
    },
    light: {
      "--bg": "#ffffff",
      "--panel": "#ffffff",
      "--fg": "#111827",
      "--muted": "#6f685f",
      "--accent": "#ff9900",
      "--green": "#35c779",
      "--line": "#e6e6e6",
    },
  };
  const ATH_LABEL_FONT_SIZE = 12;
  const ATH_LABEL_FONT_FAMILY = "IBM Plex Mono, monospace";
  const ATH_LABEL_FONT = `500 ${ATH_LABEL_FONT_SIZE}px ${ATH_LABEL_FONT_FAMILY}`;
  const CURRENT_ATH_LABEL_FONT = `700 ${ATH_LABEL_FONT_SIZE}px ${ATH_LABEL_FONT_FAMILY}`;
  const Y_VALUE_TOP_FRACTION = 0.01;
  const Y_VALUE_BOTTOM_FRACTION = 1;
  const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const HALVINGS = [
    { height: 210000, label: "1st Halving", date: "2012-11-28" },
    { height: 420000, label: "2nd Halving", date: "2016-07-09" },
    { height: 630000, label: "3rd Halving", date: "2020-05-11" },
    { height: 840000, label: "4th Halving", date: "2024-04-20" },
  ];
  const ICONS = {
    copyLink: '<svg viewBox="0 0 24 24" focusable="false" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>',
    copyCopied: '<svg viewBox="0 0 24 24" focusable="false" aria-hidden="true"><path d="M20 6 9 17l-5-5"></path></svg>',
    resetDefaults: '<svg viewBox="0 0 24 24" focusable="false" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"></path><path d="M21 3v5h-5"></path></svg>',
    resetUndo: '<svg viewBox="0 0 24 24" focusable="false" aria-hidden="true"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"></path><path d="M3 3v5h5"></path></svg>',
  };

  const state = {
    rows: [],
    startIso: "",
    endIso: "",
    currentIso: "",
    preset: "full",
    speed: 1,
    chartMode: "both",
    priceScaleMode: "log",
    daysScaleMode: "linear",
    showAthLabels: true,
    showAthMarkers: true,
    showHalvings: true,
    timeZone: DASHBOARD_TIME?.getPreferredTimeZone?.() || "UTC",
    playing: false,
    timer: null,
  };

  const dateRangeController = DASHBOARD_COMPONENTS.createIndexDateRangeController?.({
    getRows: () => state.rows,
    getDate: (row) => row?.date,
    onRange: ({ startIso, endIso }, options = {}) => {
      state.startIso = startIso || state.startIso;
      state.endIso = endIso || state.endIso;
      state.currentIso = state.endIso;
      state.preset = inferPreset(state.startIso, state.endIso) || options.preset || "";
      render();
    },
  });

  const el = {
    updatedKpi: document.getElementById("updatedKpi"),
    spotChip: document.getElementById("chipSpotPrice"),
    dailyHighKpi: document.getElementById("dailyHighKpi"),
    athKpi: document.getElementById("athKpi"),
    drawdownKpi: document.getElementById("drawdownKpi"),
    daysKpi: document.getElementById("daysKpi"),
    startInput: document.getElementById("startDateInput"),
    endInput: document.getElementById("endDateInput"),
    startBtn: document.getElementById("startDateBtn"),
    endBtn: document.getElementById("endDateBtn"),
    rangeDaysInput: document.getElementById("rangeDaysInput"),
    rangeButtons: document.getElementById("rangeButtons"),
    sliderWrap: document.getElementById("dateRangeSliderWrap"),
    startSlider: document.getElementById("dateRangeStartSlider"),
    endSlider: document.getElementById("dateRangeEndSlider"),
    selection: document.getElementById("dateRangeSelection"),
    playBtn: document.getElementById("playBtn"),
    pauseBtn: document.getElementById("pauseBtn"),
    stopBtn: document.getElementById("stopBtn"),
    speedBtn: document.getElementById("speedBtn"),
    chartModeButtons: document.getElementById("dateRangeChartControls"),
    chartGrid: document.getElementById("chartGrid"),
    pricePanel: document.getElementById("pricePanel"),
    daysPanel: document.getElementById("daysPanel"),
    priceScaleButtons: document.getElementById("priceScaleButtons"),
    daysScaleButtons: document.getElementById("daysScaleButtons"),
    priceCanvas: document.getElementById("priceCanvas"),
    daysCanvas: document.getElementById("daysCanvas"),
    priceChartLoader: document.getElementById("priceChartLoader"),
    daysChartLoader: document.getElementById("daysChartLoader"),
    athLabelsToggle: document.getElementById("toggleAthLabels"),
    athMarkersToggle: document.getElementById("toggleAthMarkers"),
    halvingsToggle: document.getElementById("toggleHalvings"),
    expandBtn: document.getElementById("dashboardExpandBtn"),
    downloadBtn: document.getElementById("dateRangeDownloadBtn"),
    settingsBtn: document.getElementById("dateRangeSettingsBtn"),
    settingsMenu: document.getElementById("dateRangeSettingsMenu"),
    downloadChartModeSelect: document.getElementById("downloadChartModeSelect"),
    downloadPriceScaleSelect: document.getElementById("downloadPriceScaleSelect"),
    downloadDaysScaleSelect: document.getElementById("downloadDaysScaleSelect"),
    downloadOrientationSelect: document.getElementById("downloadOrientationSelect"),
    downloadQualitySelect: document.getElementById("downloadQualitySelect"),
    downloadFpsSelect: document.getElementById("downloadFpsSelect"),
    downloadThemeSelect: document.getElementById("downloadThemeSelect"),
    downloadEndFrameHoldToggle: document.getElementById("downloadEndFrameHoldToggle"),
    downloadEstimateSize: document.getElementById("downloadEstimateSize"),
    downloadEstimateLength: document.getElementById("downloadEstimateLength"),
    downloadEstimateTime: document.getElementById("downloadEstimateTime"),
    settingsDownloadBtn: document.getElementById("downloadSettingsDownloadBtn"),
    copyLink: document.getElementById("copyDashboardLink"),
    reset: document.getElementById("resetDashboard"),
  };

  const updatedTimeZoneChip = DASHBOARD_COMPONENTS.createUpdatedTimeZoneChipController?.({
    getTimeZone: () => state.timeZone,
    setTimeZone: (value) => {
      state.timeZone = DASHBOARD_TIME?.setPreferredTimeZone?.(value) || value || "UTC";
      return state.timeZone;
    },
    onChange: (timeZone) => {
      state.timeZone = timeZone || state.timeZone;
      syncControls();
    },
  });

  let downloadSettings = { ...DEFAULT_DOWNLOAD_SETTINGS };
  let downloadSettingsHasStoredValue = false;
  const downloadSettingsController = window.WSBDashboardComponents?.createDownloadSettingsController({
    storageKey: DOWNLOAD_SETTINGS_KEY,
    defaults: DEFAULT_DOWNLOAD_SETTINGS,
    normalize: normalizeDownloadSettings,
    groups: {
      chartMode: { group: el.downloadChartModeSelect, multi: true, defaultValue: DEFAULT_DOWNLOAD_SETTINGS.chartMode },
      leftScale: { group: el.downloadPriceScaleSelect },
      rightScale: { group: el.downloadDaysScaleSelect },
      orientation: { group: el.downloadOrientationSelect },
      quality: { group: el.downloadQualitySelect },
      fps: { group: el.downloadFpsSelect },
      theme: { group: el.downloadThemeSelect },
    },
    checkboxes: {
      endFrameHold: { checkbox: el.downloadEndFrameHoldToggle, defaultValue: DEFAULT_DOWNLOAD_SETTINGS.endFrameHold },
    },
    afterWrite: () => {
      syncDownloadScaleAvailability();
      updateDownloadEstimates();
    },
  });
  let isDateRangeExporting = false;
  let dateRangeExportCancelRequested = false;
  let activeExportTheme = "";
  let activeExportFrameIso = "";
  let activeExportLiveRows = null;
  let spotFeed = null;
  let blocks = null;
  let observedSpotHigh = null;
  let daysSpotPresentationPending = false;
  let lastSpotPrice = null;
  let lastSpotDay = "";
  let cachedLiveRows = null;
  let cachedLiveSource = null;
  let cachedLiveAt = null;
  let cachedLivePrice = null;
  let cachedLiveDay = "";
  let activeExportPriceScaleMode = "";
  let activeExportDaysScaleMode = "";
  const scaleTransitions = CHARTING.createScaleTransitionController({
    render: () => {
      if (!state.rows.length || isDateRangeExporting) return;
      if (document.visibilityState !== "visible") {
        scaleTransitions.finish();
        return;
      }
      // On wake the publication controller paints the installed generation once.
      if (daysRefreshPresentationPending) return;
      if (state.chartMode !== "days") drawPriceChart();
      if (state.chartMode !== "price") drawDaysChart();
    },
  });
  let dateRangeDragState = null;
  let dateRangeEndSliderScrubState = {
    active: false,
    pointerId: null,
    resumeAfterRelease: false,
    captureOnWrap: false,
  };
  let dateRangePlaybackState = {
    hasSession: false,
    startIndex: 0,
    targetEndIndex: 0,
    currentEndIndex: 0,
    originalStartIndex: 0,
    originalEndIndex: 0,
    lastTimestampMs: 0,
    accumulatedMs: 0,
  };
  let pendingSpacePlayback = false;
  let daysInstalledPublicationSignature = "";
  let daysInstalledDataSignature = "";
  let daysRefreshPresentationPending = false;
  let daysRefreshAdapterRegistered = false;
  let daysInitializationComplete = false;
  let daysRefreshPresentationRetryTimer = 0;
  let daysRefreshPresentationRetryAttempts = 0;
  const chartLoaders = DASHBOARD_COMPONENTS.bindChartLoaders?.([
    el.priceChartLoader,
    el.daysChartLoader,
  ]);

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme === "light" ? "light" : "dark";
  }

  try {
    const stored = localStorage.getItem(THEME_KEY);
    applyTheme(stored === "light" || stored === "dark" ? stored : "dark");
  } catch (_) {
    applyTheme("dark");
  }

  window.addEventListener("message", (event) => {
    if (event.data && event.data.type === "quantum-dashboard-theme") {
      applyTheme(event.data.theme);
      render();
    }
  });

  window.addEventListener("storage", (event) => {
    if (event.key === THEME_KEY && (event.newValue === "light" || event.newValue === "dark")) {
      applyTheme(event.newValue);
      render();
    }
  });

  function css(name, fallback) {
    if (activeExportTheme) {
      const palette = EXPORT_THEME_PALETTES[activeExportTheme === "light" ? "light" : "dark"];
      if (palette && Object.prototype.hasOwnProperty.call(palette, name)) return palette[name];
    }
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
  }

  function setButtonIcon(iconId, svgMarkup) {
    const icon = document.getElementById(iconId);
    if (!icon || !svgMarkup) return;
    icon.outerHTML = svgMarkup.replace("<svg ", `<svg id="${iconId}" `);
  }

  function parseCsv(text) {
    const lines = String(text || "").trim().split(/\r?\n/).filter(Boolean);
    const headers = lines.shift().split(",");
    return lines.map((line) => {
      const cells = line.split(",");
      const row = {};
      headers.forEach((header, idx) => { row[header] = cells[idx] ?? ""; });
      return row;
    });
  }

  function isoFromRow(row) {
    const timestamp = String(row.timestamp || "").slice(0, 10);
    if (/^\d{4}-\d{2}-\d{2}$/.test(timestamp)) return timestamp;
    const parts = String(row.date || "").split("/");
    if (parts.length !== 3) return "";
    const year = Number(parts[2]) < 100 ? 2000 + Number(parts[2]) : Number(parts[2]);
    return `${year}-${String(parts[0]).padStart(2, "0")}-${String(parts[1]).padStart(2, "0")}`;
  }

  function addDays(iso, days) {
    const d = new Date(`${iso}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  }

  function dayDiff(a, b) {
    return Math.round((new Date(`${b}T00:00:00Z`) - new Date(`${a}T00:00:00Z`)) / 86400000);
  }

  function fmtDate(iso) {
    if (!iso) return "-";
    if (activeExportFrameIso) return window.WSBDashboardExport.formatDailyDate(iso);
    const d = new Date(`${iso}T00:00:00Z`);
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  }

  function fmtShortDate(iso) {
    if (!iso) return "00/00/00";
    const d = new Date(`${iso}T00:00:00Z`);
    return `${d.getUTCMonth() + 1}/${d.getUTCDate()}/${String(d.getUTCFullYear()).slice(2)}`;
  }

  function fmtUsd(value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n <= PRICE_FALLBACK) return "Not Valued";
    if (n < 1) return `${trimNumber((n * 100).toFixed(3))}¢`;
    return `$${trimNumber(n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }))}`;
  }

  function fmtCurrentPrice(value) {
    const n = Number(value);
    if (!Number.isFinite(n) || n <= PRICE_FALLBACK) return "Not Valued";
    if (n < 1) return `${trimNumber((n * 100).toFixed(3))}¢`;
    if (n < 100000) {
      return `$${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    }
    return `$${n.toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
  }

  function trimNumber(value) {
    return String(value).replace(/(\.\d*?)0+$/u, "$1").replace(/\.$/u, "");
  }

  function isNotValued(value) {
    const n = Number(value);
    return !Number.isFinite(n) || n <= PRICE_FALLBACK;
  }

  function isScaleMode(value) {
    return value === "linear" || value === "log";
  }

  function isChartMode(value) {
    return value === "both" || value === "price" || value === "days";
  }

  function firstValuedPrice() {
    const row = state.rows.find((candidate) => !isNotValued(candidate.price));
    return row ? row.price : PRICE_FALLBACK * 10;
  }

  function fmtPct(value) {
    const n = Number(value);
    return Number.isFinite(n) ? `${n.toFixed(2)}%` : "N/A";
  }

  function clampIso(iso) {
    const min = state.rows[0]?.date;
    const max = state.rows[state.rows.length - 1]?.date;
    if (!min || !max) return iso || "";
    if (!iso || iso < min) return min;
    if (iso > max) return max;
    return iso;
  }

  function findIndex(iso, mode = "nearest") {
    return dateRangeController?.findIndex(iso, mode) ?? -1;
  }

  function getPresetStart(preset, endIso) {
    const first = state.rows[0]?.date || "";
    if (!endIso) return first;
    if (preset === "full") return first;
    if (preset === "ytd") return clampIso(`${endIso.slice(0, 4)}-01-01`);
    const years = Number.parseInt(String(preset).replace("y", ""), 10);
    if (Number.isFinite(years)) {
      const d = new Date(`${endIso}T00:00:00Z`);
      d.setUTCFullYear(d.getUTCFullYear() - years);
      return clampIso(d.toISOString().slice(0, 10));
    }
    return first;
  }

  function inferPreset(startIso, endIso) {
    const latest = state.rows[state.rows.length - 1]?.date;
    if (!latest || endIso !== latest) return "";
    return ["full", "ytd", "1y", "2y", "4y", "8y"].find((preset) => getPresetStart(preset, endIso) === startIso) || "";
  }

  function normalizeState() {
    state.startIso = clampIso(state.startIso);
    state.endIso = clampIso(state.endIso);
    if (state.startIso > state.endIso) state.startIso = state.endIso;
    state.currentIso = clampIso(state.currentIso || state.endIso);
    if (state.currentIso < state.startIso) state.currentIso = state.startIso;
    if (state.currentIso > state.endIso) state.currentIso = state.endIso;
    state.preset = inferPreset(state.startIso, state.endIso) || state.preset || "";
    if (!isChartMode(state.chartMode)) state.chartMode = "both";
  }

  function maxRangeIndex() {
    return dateRangeController?.maxIndex() ?? Math.max(0, state.rows.length - 1);
  }

  function indexPercent(index) {
    return dateRangeController?.indexPercent(index) ?? 0;
  }

  function getCurrentRangeIndices() {
    return dateRangeController?.getRangeIndices(state.startIso, state.endIso)
      || { startIndex: 0, endIndex: maxRangeIndex(), minIndex: 0, maxIndex: maxRangeIndex() };
  }

  function setRangeByIndices(startIndex, endIndex, options = {}) {
    dateRangeController?.setRangeByIndices(startIndex, endIndex, options);
  }

  function getDateRangeIndexFromPointerX(clientX) {
    return dateRangeController?.indexFromPointer(clientX, el.sliderWrap);
  }

  function applyPlaybackEndScrubIndex(nextIndex) {
    if (!Number.isFinite(nextIndex) || !state.rows.length) return null;
    const maxIdx = maxRangeIndex();
    const clamped = Math.max(0, Math.min(maxIdx, Math.round(nextIndex)));
    const startIndex = dateRangePlaybackState.hasSession
      ? dateRangePlaybackState.startIndex
      : getCurrentRangeIndices().startIndex;
    const safeEnd = Math.max(startIndex, clamped);
    setRangeByIndices(startIndex, safeEnd);
    if (dateRangePlaybackState.hasSession) {
      dateRangePlaybackState.currentEndIndex = safeEnd;
    }
    return safeEnd;
  }

  function readState() {
    try {
      const shareState = DASHBOARD_COMPONENTS.readShareState();
      const parsed = shareState || JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      Object.assign(state, {
        startIso: typeof parsed.startIso === "string" ? parsed.startIso : state.startIso,
        endIso: typeof parsed.endIso === "string" ? parsed.endIso : state.endIso,
        currentIso: typeof parsed.currentIso === "string" ? parsed.currentIso : state.currentIso,
        preset: typeof parsed.preset === "string" ? parsed.preset : state.preset,
        speed: SPEEDS.includes(Number(parsed.speed)) ? Number(parsed.speed) : state.speed,
        chartMode: isChartMode(parsed.chartMode) ? parsed.chartMode : state.chartMode,
        priceScaleMode: isScaleMode(parsed.priceScaleMode) ? parsed.priceScaleMode : state.priceScaleMode,
        daysScaleMode: isScaleMode(parsed.daysScaleMode) ? parsed.daysScaleMode : state.daysScaleMode,
        showAthLabels: typeof parsed.showAthLabels === "boolean" ? parsed.showAthLabels : state.showAthLabels,
        showAthMarkers: typeof parsed.showAthMarkers === "boolean" ? parsed.showAthMarkers : state.showAthMarkers,
        showHalvings: typeof parsed.showHalvings === "boolean" ? parsed.showHalvings : state.showHalvings,
      });
      if (shareState && typeof parsed.timeZone === "string") {
        state.timeZone = DASHBOARD_TIME?.setPreferredTimeZone?.(parsed.timeZone) || parsed.timeZone;
      }
      return parsed;
    } catch (_) {
      return {};
    }
  }

  function captureShareState() {
    const session = dateRangePlaybackState;
    return {
      startIso: state.startIso,
      endIso: state.endIso,
      currentIso: state.currentIso,
      preset: state.preset,
      speed: state.speed,
      chartMode: state.chartMode,
      priceScaleMode: state.priceScaleMode,
      daysScaleMode: state.daysScaleMode,
      showAthLabels: state.showAthLabels,
      showAthMarkers: state.showAthMarkers,
      showHalvings: state.showHalvings,
      timeZone: state.timeZone || "UTC",
      pausedPlaybackSession: session.hasSession ? {
        startIso: state.rows[session.startIndex]?.date,
        targetEndIso: state.rows[session.targetEndIndex]?.date,
        currentEndIso: state.endIso,
      } : null,
    };
  }

  function restorePausedPlaybackSession(saved) {
    const session = saved?.pausedPlaybackSession;
    if (!session || typeof session.startIso !== "string"
      || typeof session.targetEndIso !== "string" || typeof session.currentEndIso !== "string") return false;
    const startIndex = findIndex(clampIso(session.startIso), "ceil");
    const targetEndIndex = Math.max(startIndex, findIndex(clampIso(session.targetEndIso), "floor"));
    const currentEndIndex = Math.max(startIndex, Math.min(targetEndIndex, findIndex(clampIso(session.currentEndIso), "floor")));
    dateRangePlaybackState = {
      hasSession: true,
      startIndex,
      targetEndIndex,
      currentEndIndex,
      originalStartIndex: startIndex,
      originalEndIndex: targetEndIndex,
      lastTimestampMs: 0,
      accumulatedMs: 0,
    };
    state.startIso = state.rows[startIndex].date;
    state.endIso = state.rows[currentEndIndex].date;
    state.currentIso = state.endIso;
    state.playing = false;
    updatePlaybackActiveFlag();
    return true;
  }

  function saveState() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(captureShareState()));
    } catch (_) {}
  }

  function getCurrentTheme() {
    return document.documentElement.dataset.theme === "light" ? "light" : "dark";
  }

  function normalizeDownloadSettings(settings = {}) {
    const chartMode = ["both", "left", "right"].includes(settings.chartMode) ? settings.chartMode : DEFAULT_DOWNLOAD_SETTINGS.chartMode;
    const quality = ["720", "1080", "1440", "2160"].includes(String(settings.quality)) ? String(settings.quality) : DEFAULT_DOWNLOAD_SETTINGS.quality;
    const orientation = ["landscape", "portrait", "square"].includes(settings.orientation) ? settings.orientation : DEFAULT_DOWNLOAD_SETTINGS.orientation;
    const theme = settings.theme === "dark" ? "dark" : settings.theme === "light" ? "light" : getCurrentTheme();
    const leftScale = isScaleMode(settings.leftScale) ? settings.leftScale : DEFAULT_DOWNLOAD_SETTINGS.leftScale;
    const rightScale = isScaleMode(settings.rightScale) ? settings.rightScale : DEFAULT_DOWNLOAD_SETTINGS.rightScale;
    const rawFps = Number(settings.fps);
    const fps = DATE_RANGE_PLAYBACK_FPS_OPTIONS.includes(rawFps) ? String(rawFps) : String(DEFAULT_RANGE_PLAYBACK_FPS);
    const endFrameHold = settings.endFrameHold !== false;
    return { chartMode, quality, orientation, theme, fps, leftScale, rightScale, endFrameHold };
  }

  function getDownloadSettingGroupValue(group) {
    const groupMap = new Map([
      [el.downloadChartModeSelect, "chartMode"],
      [el.downloadPriceScaleSelect, "leftScale"],
      [el.downloadDaysScaleSelect, "rightScale"],
      [el.downloadOrientationSelect, "orientation"],
      [el.downloadQualitySelect, "quality"],
      [el.downloadFpsSelect, "fps"],
      [el.downloadThemeSelect, "theme"],
    ]);
    const key = groupMap.get(group);
    if (key && downloadSettingsController) return downloadSettingsController.getGroupValue(key);
    return window.WSBDashboardComponents.getButtonGroupValue(group, {
      multi: group === el.downloadChartModeSelect,
      defaultValue: group === el.downloadChartModeSelect ? DEFAULT_DOWNLOAD_SETTINGS.chartMode : "",
    });
  }

  function setDownloadSettingGroupValue(group, value) {
    const groupMap = new Map([
      [el.downloadChartModeSelect, "chartMode"],
      [el.downloadPriceScaleSelect, "leftScale"],
      [el.downloadDaysScaleSelect, "rightScale"],
      [el.downloadOrientationSelect, "orientation"],
      [el.downloadQualitySelect, "quality"],
      [el.downloadFpsSelect, "fps"],
      [el.downloadThemeSelect, "theme"],
    ]);
    const key = groupMap.get(group);
    if (key && downloadSettingsController) {
      downloadSettingsController.setGroupValue(key, value);
      return;
    }
    window.WSBDashboardComponents.setButtonGroupValue(group, value, {
      multi: group === el.downloadChartModeSelect,
      defaultValue: DEFAULT_DOWNLOAD_SETTINGS.chartMode,
    });
  }

  function syncDownloadScaleAvailability() {
    window.WSBDashboardComponents.syncDependentButtonGroupAvailability({
      chartGroup: el.downloadChartModeSelect,
      sides: [
        { value: "left", group: el.downloadPriceScaleSelect },
        { value: "right", group: el.downloadDaysScaleSelect },
      ],
    });
  }

  function readDownloadSettingsControls() {
    return downloadSettingsController?.readControls()
      || normalizeDownloadSettings({
        chartMode: getDownloadSettingGroupValue(el.downloadChartModeSelect),
        leftScale: getDownloadSettingGroupValue(el.downloadPriceScaleSelect),
        rightScale: getDownloadSettingGroupValue(el.downloadDaysScaleSelect),
        orientation: getDownloadSettingGroupValue(el.downloadOrientationSelect),
        quality: getDownloadSettingGroupValue(el.downloadQualitySelect),
        fps: getDownloadSettingGroupValue(el.downloadFpsSelect),
        theme: getDownloadSettingGroupValue(el.downloadThemeSelect),
        endFrameHold: el.downloadEndFrameHoldToggle?.checked !== false,
      });
  }

  function syncDownloadSettingsControls() {
    downloadSettings = normalizeDownloadSettings(downloadSettings);
    if (downloadSettingsController) {
      downloadSettingsController.setSettings(downloadSettings);
      downloadSettings = downloadSettingsController.getSettings();
      return;
    }
  }

  function persistDownloadSettingsFromControls() {
    if (downloadSettingsController) {
      downloadSettings = downloadSettingsController.save();
      downloadSettingsHasStoredValue = downloadSettingsController.hasStoredSettings();
      return;
    }
  }

  function loadDownloadSettings() {
    if (downloadSettingsController) {
      downloadSettings = downloadSettingsController.load();
      downloadSettingsHasStoredValue = downloadSettingsController.hasStoredSettings();
    }
  }

  function getPlaybackSpeedMultiplier(fps) {
    return Math.max(0.25, (Number(fps) || DEFAULT_RANGE_PLAYBACK_FPS) / DEFAULT_RANGE_PLAYBACK_FPS);
  }

  function buildExportFrameIndices(startIndex, endIndex, playbackFps, includeEndFrameHold = true) {
    const start = Math.round(Number(startIndex));
    const end = Math.round(Number(endIndex));
    const safeStart = Number.isFinite(start) ? start : 0;
    const safeEnd = Number.isFinite(end) ? end : safeStart;
    const startHoldFrames = includeEndFrameHold
      ? Math.max(0, Math.round(DATE_RANGE_EXPORT_START_HOLD_SECONDS * DATE_RANGE_EXPORT_VIDEO_FPS))
      : 0;
    const endHoldFrames = includeEndFrameHold
      ? Math.max(0, Math.round(DATE_RANGE_EXPORT_END_HOLD_SECONDS * DATE_RANGE_EXPORT_VIDEO_FPS))
      : 0;
    const frames = [
      ...Array.from({ length: startHoldFrames }, () => safeEnd),
    ];

    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
      frames.push(safeEnd);
      frames.push(...Array.from({ length: endHoldFrames }, () => safeEnd));
      return frames.length ? frames : [safeStart];
    }

    const speed = getPlaybackSpeedMultiplier(playbackFps);
    const span = end - start;
    const motionFrames = [];
    let frameNumber = 0;
    let lastIndex = null;
    while (true) {
      const offset = Math.floor(frameNumber * speed);
      if (offset > span) break;
      const index = start + offset;
      motionFrames.push(index);
      lastIndex = index;
      frameNumber += 1;
      if (frameNumber > (span / speed) + DATE_RANGE_EXPORT_VIDEO_FPS + 2) break;
    }
    if (lastIndex !== end) motionFrames.push(end);
    frames.push(...(motionFrames.length ? motionFrames : [start, end]));
    frames.push(...Array.from({ length: endHoldFrames }, () => end));
    return frames.length ? frames : [start, end];
  }

  function getDownloadDimensions(settings) {
    return window.WSBDashboardExport.getDimensions(settings);
  }

  function getExportLayoutMetrics(settings) {
    return window.WSBDashboardExport.getLayoutMetrics(settings);
  }

  function getExportReferenceLayoutSettings(settings) {
    return window.WSBDashboardExport.getReferenceSettings(settings, 1080);
  }

  function getExportBitrate(settings) {
    return window.WSBDashboardExport.getBitrate(settings);
  }

  function canUseDeterministicWebCodecsExport() {
    return !!window.WSBDashboardExport?.hasWebCodecsExportSupport?.();
  }

  function updateDownloadEstimates() {
    if (!el.downloadEstimateSize || !el.downloadEstimateLength || !el.downloadEstimateTime || !state.rows.length) return;
    const settings = normalizeDownloadSettings(readDownloadSettingsControls());
    const startIndex = Math.max(0, findIndex(state.startIso, "ceil"));
    const endIndex = Math.max(startIndex, findIndex(state.currentIso || state.endIso, "floor"));
    const frameIndices = buildExportFrameIndices(startIndex, endIndex, Number(settings.fps), settings.endFrameHold);
    const uniqueFrameCount = new Set(frameIndices).size;
    const videoSeconds = frameIndices.length / DATE_RANGE_EXPORT_VIDEO_FPS;
    const chartCount = settings.chartMode === "both" ? 2 : 1;
    const estimate = window.WSBDashboardExport.estimateDownload(settings, {
      frameCount: frameIndices.length,
      uniqueFrameCount,
      videoSeconds,
      chartCount,
      bitrate: getExportBitrate(settings),
      fallbackFrameSeconds: 0.004,
      encodeFrameSeconds: 0.0005,
    });
    el.downloadEstimateSize.textContent = estimate.sizeText;
    el.downloadEstimateLength.textContent = estimate.lengthText;
    el.downloadEstimateTime.textContent = canUseDeterministicWebCodecsExport() ? estimate.timeText : "--";
  }

  function setupCanvas(canvas) {
    const rect = canvas.getBoundingClientRect();
    const dpr = Math.max(1, window.devicePixelRatio || 1);
    const forcedWidth = Number(canvas.__exportWidth);
    const forcedHeight = Number(canvas.__exportHeight);
    const useForcedSize = Number.isFinite(forcedWidth) && forcedWidth > 0 && Number.isFinite(forcedHeight) && forcedHeight > 0;
    const width = useForcedSize ? Math.round(forcedWidth) : Math.max(1, Math.round(rect.width));
    const height = useForcedSize ? Math.round(forcedHeight) : Math.max(1, Math.round(rect.height));
    const forcedScale = Number(canvas.__exportPixelScale);
    const scale = useForcedSize ? Math.max(1, Number.isFinite(forcedScale) ? forcedScale : 1) : dpr;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext("2d");
    // Use the actual backing dimensions so rounding a panel to whole pixels
    // cannot shrink its contents when composited into the export layout.
    ctx.setTransform(canvas.width / width, 0, 0, canvas.height / height, 0, 0);
    return { ctx, width, height };
  }

  function selectedDaysSpotQuote(publishedAt = state.rows[state.rows.length - 1]?.timestamp) {
    return spotFeed?.newerThan ? spotFeed.newerThan(publishedAt) : spotFeed?.current();
  }

  function latestRows(rows, quote = selectedDaysSpotQuote(rows.at(-1)?.timestamp)) {
    const priced = ATH_LIVE.withQuote(rows, quote, Date.now(), observedSpotHigh);
    return ATH_LIVE.withBlock(priced, rows, blocks);
  }

  function currentLiveRows() {
    const quote = selectedDaysSpotQuote();
    const today = new Date().toISOString().slice(0, 10);
    if (cachedLiveRows && cachedLiveSource === state.rows && cachedLiveAt === (quote?.at ?? null)
        && cachedLivePrice === (quote?.price ?? null) && cachedLiveDay === today) {
      return cachedLiveRows;
    }
    cachedLiveSource = state.rows;
    cachedLiveAt = quote?.at ?? null;
    cachedLivePrice = quote?.price ?? null;
    cachedLiveDay = today;
    cachedLiveRows = latestRows(state.rows, quote);
    return cachedLiveRows;
  }

  function liveViewAllowed() {
    const latestDate = state.rows[state.rows.length - 1]?.date;
    return !!latestDate && !isDateRangeExporting && !state.playing
      && !dateRangePlaybackState.hasSession && state.endIso === latestDate
      && state.currentIso === state.endIso;
  }

  function visibleRows() {
    const start = findIndex(state.startIso, "ceil");
    const end = findIndex(activeExportFrameIso || state.currentIso, "floor");
    const source = activeExportFrameIso ? (activeExportLiveRows || state.rows)
      : liveViewAllowed() ? currentLiveRows() : state.rows;
    const rows = source.slice(Math.max(0, start), Math.max(start, end) + 1);
    if (source.length > state.rows.length && end === state.rows.length - 1) rows.push(source[source.length - 1]);
    return rows;
  }

  function drawHalvings(ctx, rows, xFor, top, bottom, mode) {
    const start = rows[0];
    const end = rows[rows.length - 1];
    if (!start || !end) return;
    const colors = chartColors();
    ctx.save();
    ctx.strokeStyle = colors.halving;
    ctx.setLineDash([6, 6]);
    ctx.lineWidth = 1;
    ctx.fillStyle = colors.halvingLabel;
    ctx.font = ATH_LABEL_FONT;
    HALVINGS.forEach((halving) => {
      const visible = mode === "height"
        ? halving.height >= start.height && halving.height <= end.height
        : halving.date >= start.date && halving.date <= end.date;
      if (!visible) return;
      const x = mode === "height" ? xFor({ height: halving.height }) : xFor({ date: halving.date });
      ctx.beginPath();
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(x, bottom);
      ctx.lineTo(x, bottom + 8);
      ctx.stroke();
      ctx.save();
      ctx.translate(x - 7, bottom - 6);
      ctx.rotate(-Math.PI / 2);
      ctx.fillText(halving.label, 0, 0);
      ctx.restore();
    });
    ctx.restore();
  }

  function drawLine(ctx, rows, xFor, yFor, key, color, width) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    let started = false;
    rows.forEach((row) => {
      const x = xFor(row);
      const y = yFor(row[key], row);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      if (!started) {
        ctx.beginPath();
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    });
    if (started) ctx.stroke();
    ctx.restore();
  }

  function drawPriceLine(ctx, rows, xFor, yFor, color, width) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    const flushRun = (run) => {
      if (!run.length) return;
      if (run.length === 1) {
        const point = run[0];
        ctx.beginPath();
        ctx.arc(point.x, point.y, width / 2, 0, Math.PI * 2);
        ctx.fill();
        return;
      }
      ctx.beginPath();
      run.forEach((point, index) => {
        if (index === 0) ctx.moveTo(point.x, point.y);
        else ctx.lineTo(point.x, point.y);
      });
      ctx.stroke();
    };

    let run = [];
    let runValued = null;
    rows.forEach((row) => {
      const x = xFor(row);
      const y = yFor(row.price, row);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      const valued = !isNotValued(row.price);
      if (runValued !== null && valued !== runValued) {
        flushRun(run);
        run = [];
      }
      run.push({ x, y });
      runValued = valued;
    });
    flushRun(run);
    ctx.restore();
  }

  function drawAthMarkers(ctx, rows, xFor, yFor, pad, plotW, plotH, color) {
    const markerRows = rows.filter((row) => row.isAth && !isNotValued(row.price));
    if (!markerRows.length) return;
    ctx.save();
    ctx.fillStyle = color;
    markerRows.forEach((row) => {
      const x = xFor(row);
      const y = yFor(row.price, row);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      if (x < pad.left || x > pad.left + plotW || y < pad.top || y > pad.top + plotH) return;
      ctx.beginPath();
      ctx.arc(x, y, 1.5, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();
  }

  function drawAthResetMarkers(ctx, rows, xFor, yFor, pad, plotW, plotH, color) {
    const markerRows = rows.filter((row) => row.isAth && !isNotValued(row.price));
    if (!markerRows.length) return;
    ctx.save();
    ctx.fillStyle = color;
    markerRows.forEach((row) => {
      const x = xFor(row);
      const y = yFor(row.daysSinceAth, row);
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      if (x < pad.left || x > pad.left + plotW || y < pad.top || y > pad.top + plotH) return;
      ctx.beginPath();
      ctx.arc(x, y, 1.5, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();
  }

  function logicalCanvasWidth(canvas) {
    // Export pixels are independent of the viewer's screen DPR and video quality.
    return Number(canvas.__exportWidth) || canvas.width / Math.max(1, window.devicePixelRatio || 1);
  }

  function chartLabelSizes(width = window.innerWidth) {
    const safeWidth = Number.isFinite(width) ? width : window.innerWidth;
    const progress = Math.max(0, Math.min(1, (safeWidth - 420) / 900));
    const tick = 12 + (progress * 6);
    return {
      yTick: Number(tick.toFixed(2)),
      currentValue: Number((tick * 1.12).toFixed(2)),
    };
  }

  function chartColors() {
    const isLight = activeExportTheme ? activeExportTheme === "light" : document.documentElement.dataset.theme === "light";
    return {
      isLight,
      bg: css("--chart-bg", isLight ? "#ffffff" : "#000000"),
      fg: css("--fg", isLight ? "#1c1b19" : "#f1f5f7"),
      muted: css("--muted", isLight ? "#6f685f" : "#95a6ae"),
      grid: isLight ? "#e6e6e6" : "#242424",
      overlappedTick: isLight ? "rgba(0,0,0,0.26)" : "rgba(255,255,255,0.22)",
      halving: isLight ? "rgba(28,27,25,0.48)" : "rgba(255,255,255,0.65)",
      halvingLabel: isLight ? "rgba(28,27,25,0.82)" : "#f1f5f7",
      athLabel: isLight ? "rgba(28,27,25,0.54)" : "lightgray",
    };
  }

  function drawYGrid(ctx, ticks, yFor, pad, plotW, plotH, formatter, currentY = null, options = {}) {
    const labelSizes = chartLabelSizes(logicalCanvasWidth(ctx.canvas));
    const colors = chartColors();
    const tickFontSize = labelSizes.yTick;
    const currentFontSize = labelSizes.currentValue;
    const overlapRadius = Number.isFinite(currentY) ? ((tickFontSize + currentFontSize) / 2) + 2 : 0;
    const plotRight = pad.left + plotW;
    ctx.save();
    ctx.font = `500 ${tickFontSize}px IBM Plex Mono, monospace`;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ticks.forEach((entry) => {
      const tick = typeof entry === "number" ? entry : entry.value;
      const y = typeof entry === "number" ? yFor(tick) : entry.y;
      const tickAlpha = typeof entry === "number" ? 1 : entry.alpha;
      ctx.globalAlpha = tickAlpha;
      if (!Number.isFinite(y) || y < pad.top - 1 || y > pad.top + plotH + 1 || ctx.globalAlpha <= 0) return;
      ctx.strokeStyle = colors.grid;
      ctx.lineWidth = 1;
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();

      const overlapsCurrent = Number.isFinite(currentY) && Math.abs(y - currentY) < overlapRadius;
      // A shared tick can keep one gridline while its scale-specific text
      // crossfades at the same moving position.
      const labels = options.labelLayers?.(tick) || [{ text: formatter(tick), alpha: 1 }];
      labels.forEach(({ text: label, alpha }) => {
        if (alpha <= 0) return;
        ctx.globalAlpha = tickAlpha * alpha;
        let labelFontSize = tickFontSize;
        ctx.font = `500 ${labelFontSize}px IBM Plex Mono, monospace`;
        if (label === "Not Valued") {
          labelFontSize = Math.min(labelFontSize * 0.78, 12);
          ctx.font = `500 ${labelFontSize}px IBM Plex Mono, monospace`;
          const availableWidth = Math.max(24, logicalCanvasWidth(ctx.canvas) - plotRight - 12);
          while (ctx.measureText(label).width > availableWidth && labelFontSize > 8) {
            labelFontSize -= 1;
            ctx.font = `500 ${labelFontSize}px IBM Plex Mono, monospace`;
          }
        }
        ctx.fillStyle = overlapsCurrent ? colors.overlappedTick : colors.muted;
        ctx.fillText(label, plotRight + 8, y + (options.centerLabels ? 0 : labelFontSize * 0.36));
      });
    });
    ctx.restore();
  }

  function drawCurrentValueLabel(ctx, text, y, width, pad) {
    if (!text || !Number.isFinite(y)) return;
    const labelSizes = chartLabelSizes(width);
    const colors = chartColors();
    const x = width - pad.right + 8;
    ctx.save();
    let fontSize = labelSizes.currentValue;
    const availableWidth = Math.max(24, pad.right - 12);
    ctx.font = `${fontSize}px IBM Plex Mono, monospace`;
    while (ctx.measureText(text).width > availableWidth && fontSize > 8) {
      fontSize -= 1;
      ctx.font = `${fontSize}px IBM Plex Mono, monospace`;
    }
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.strokeStyle = colors.bg;
    ctx.lineWidth = 5;
    ctx.strokeText(text, x, y);
    ctx.fillStyle = colors.fg;
    ctx.fillText(text, x, y);
    ctx.restore();
  }

  function completedAthCycles(rows) {
    const out = [];
    for (let i = 0; i < rows.length - 1; i += 1) {
      const current = rows[i];
      const next = rows[i + 1];
      if (!current || !next) continue;
      if (next.daysSinceAth === 0 && current.daysSinceAth >= 180 && !isNotValued(current.athPrice)) {
        out.push({
          athDate: current.athDate,
          athPrice: current.athPrice,
          resetDate: next.date,
          days: current.daysSinceAth,
        });
      }
    }
    return out;
  }

  function shouldShowCompletedAthLabel(cycle) {
    return !String(cycle?.athDate || "").startsWith("2024");
  }

  function filteredCompletedAthLabels(cycles, yearKey, activeAthDate = "") {
    const visibleCycles = cycles.filter(shouldShowCompletedAthLabel);
    const visible2021Cycles = visibleCycles.filter((cycle) => String(cycle?.[yearKey] || "").startsWith("2021"));
    const hideFirst2021 = visible2021Cycles.length > 1 || String(activeAthDate || "").startsWith("2021");
    const hidden2021Value = hideFirst2021 ? visible2021Cycles[0]?.[yearKey] : "";
    return visibleCycles.filter((cycle) => !hidden2021Value || cycle?.[yearKey] !== hidden2021Value);
  }

  function drawOutlinedText(ctx, text, x, y, options = {}) {
    const colors = chartColors();
    const color = options.color || colors.athLabel;
    ctx.save();
    ctx.font = options.font || ATH_LABEL_FONT;
    ctx.textAlign = options.align || "right";
    ctx.textBaseline = options.baseline || "bottom";
    ctx.lineJoin = "round";
    ctx.strokeStyle = options.stroke || colors.bg;
    ctx.lineWidth = options.strokeWidth || 5;
    ctx.strokeText(text, x, y);
    ctx.fillStyle = color;
    ctx.fillText(text, x, y);
    ctx.restore();
  }

  function offscreenLeftAth(rows) {
    const latest = rows[rows.length - 1];
    if (!latest || isNotValued(latest.athPrice)) return null;
    return latest.athDate && latest.athDate < rows[0].date
      ? { price: latest.athPrice, date: latest.athDate }
      : null;
  }

  function drawLeftEdgeAthMarker(ctx, ath, y, pad, plotW, bg, color, options = {}) {
    if (!ath || !Number.isFinite(y)) return;
    const plotLeft = pad.left;
    const plotRight = pad.left + plotW;
    const markerX = plotLeft;
    const markerY = y;
    const label = options.labelMode === "date" ? fmtDate(ath.date) : fmtCurrentPrice(ath.price);
    ctx.save();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(markerX, markerY);
    ctx.lineTo(markerX + 8, markerY - 4);
    ctx.lineTo(markerX + 8, markerY + 4);
    ctx.closePath();
    ctx.fill();

    let fontSize = ATH_LABEL_FONT_SIZE;
    ctx.font = `${fontSize}px ${ATH_LABEL_FONT_FAMILY}`;
    const labelX = markerX + 15;
    const availableWidth = Math.max(24, plotRight - labelX - 4);
    while (ctx.measureText(label).width > availableWidth && fontSize > 8) {
      fontSize -= 1;
      ctx.font = `${fontSize}px ${ATH_LABEL_FONT_FAMILY}`;
    }
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    ctx.strokeStyle = bg;
    ctx.lineWidth = 5;
    ctx.strokeText(label, labelX, markerY);
    ctx.fillStyle = color;
    ctx.fillText(label, labelX, markerY);
    ctx.restore();
  }

  function shouldPlaceCurrentAthLabelRight(ctx, markerX, athPrice, athDate) {
    if (!Number.isFinite(markerX)) return false;
    const labels = [
      { text: fmtCurrentPrice(athPrice), font: CURRENT_ATH_LABEL_FONT },
      { text: fmtDate(athDate), font: ATH_LABEL_FONT },
    ];
    return labels.some(({ text, font }) => {
      ctx.save();
      ctx.font = font;
      const textWidth = ctx.measureText(text).width;
      ctx.restore();
      return markerX - 8 - textWidth < 4;
    });
  }

  function boxesOverlap(a, b) {
    return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  }

  function makeUtcDate(iso) {
    const ms = Date.parse(`${iso}T00:00:00Z`);
    return Number.isFinite(ms) ? new Date(ms) : null;
  }

  function makeDatePicker(opts) {
    return window.WSBDashboardComponents.createDatePicker(opts);
  }

  function buildTimeTicks(rows, plotW) {
    if (!Array.isArray(rows) || rows.length < 2) return [];
    const firstDate = makeUtcDate(rows[0].date);
    const lastDate = makeUtcDate(rows[rows.length - 1].date);
    if (!firstDate || !lastDate) return [];
    const monthStarts = [];
    let cursor = new Date(Date.UTC(firstDate.getUTCFullYear(), firstDate.getUTCMonth(), 1));
    const firstMs = firstDate.getTime();
    const lastMs = lastDate.getTime();
    while (cursor.getTime() <= lastMs) {
      const ms = cursor.getTime();
      if (ms >= firstMs && ms <= lastMs) monthStarts.push(new Date(ms));
      cursor = new Date(Date.UTC(cursor.getUTCFullYear(), cursor.getUTCMonth() + 1, 1));
    }
    if (!monthStarts.length) return [];

    const maxTicks = Math.max(4, Math.floor(plotW / 88));
    const isMultiYearRange = lastDate.getUTCFullYear() > firstDate.getUTCFullYear();
    const selected = [];
    if (isMultiYearRange) {
      const tiers = [
        [0],
        [0, 6],
        [0, 4, 8],
        [0, 3, 6, 9],
        [0, 2, 4, 6, 8, 10],
        [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
      ];
      for (let tier = tiers.length - 1; tier >= 0; tier -= 1) {
        const monthSet = new Set(tiers[tier]);
        const candidates = monthStarts.filter((date) => monthSet.has(date.getUTCMonth()));
        if (candidates.length && candidates.length <= maxTicks) {
          selected.push(...candidates);
          break;
        }
      }
      if (!selected.length) {
        const janTicks = monthStarts.filter((date) => date.getUTCMonth() === 0);
        const stride = Math.max(1, Math.ceil(janTicks.length / maxTicks));
        for (let i = 0; i < janTicks.length; i += stride) selected.push(janTicks[i]);
      }
    } else {
      const stride = Math.max(1, Math.ceil(monthStarts.length / maxTicks));
      for (let i = 0; i < monthStarts.length; i += stride) selected.push(monthStarts[i]);
    }

    return selected.map((date) => ({
      date,
      iso: date.toISOString().slice(0, 10),
      label: date.getUTCMonth() === 0 ? String(date.getUTCFullYear()) : MONTH_SHORT[date.getUTCMonth()],
    }));
  }

  function drawChartTitle(ctx, title, width, pad) {
    const labelSizes = chartLabelSizes(width);
    const colors = chartColors();
    ctx.save();
    ctx.fillStyle = colors.fg;
    ctx.font = `700 ${Math.max(16, labelSizes.yTick * 1.1).toFixed(2)}px Space Grotesk, system-ui, sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText(title, width / 2, 14);
    ctx.restore();
  }

  function drawXAxisTicks(ctx, ticks, xForIso, pad, plotW, plotH, labelOffset = 14) {
    if (!Array.isArray(ticks) || !ticks.length) return;
    const labelSizes = chartLabelSizes(logicalCanvasWidth(ctx.canvas));
    const colors = chartColors();
    const tickFontSize = labelSizes.yTick;
    const top = pad.top;
    const bottom = pad.top + plotH;
    ctx.save();
    ctx.strokeStyle = colors.grid;
    ctx.lineWidth = 1;
    ctx.fillStyle = colors.muted;
    ctx.font = `500 ${tickFontSize}px IBM Plex Mono, monospace`;
    ticks.forEach((tick) => {
      const x = xForIso(tick.iso);
      if (!Number.isFinite(x) || x < pad.left - 1 || x > pad.left + plotW + 1) return;
      ctx.beginPath();
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(x, bottom);
      ctx.lineTo(x, bottom + 8);
      ctx.stroke();
      ctx.save();
      ctx.translate(x - 8, bottom + labelOffset);
      ctx.rotate(-Math.PI / 5);
      ctx.textAlign = "right";
      ctx.textBaseline = "top";
      ctx.fillText(String(tick.label), 0, 0);
      ctx.restore();
    });
    ctx.restore();
  }

  function priceTicks(minPrice, maxPrice, includeFallback = true) {
    const minPow = Math.floor(Math.log10(Math.max(PRICE_FALLBACK, minPrice)));
    const maxPow = Math.ceil(Math.log10(Math.max(PRICE_FALLBACK * 10, maxPrice)));
    const ticks = includeFallback ? [PRICE_FALLBACK] : [];
    for (let pow = minPow; pow <= maxPow; pow += 1) {
      const value = 10 ** pow;
      if (value >= minPrice * 0.98 && value < maxPrice * 0.98) ticks.push(value);
    }
    return Array.from(new Set(ticks)).sort((a, b) => a - b);
  }

  function priceLinearTicks(minPrice, maxPrice, includeFallback = true) {
    const ticks = linearTicks(maxPrice, 5).filter((value) => value >= minPrice * 0.98 && value <= maxPrice * 1.02);
    if (includeFallback) ticks.unshift(PRICE_FALLBACK);
    return Array.from(new Set(ticks)).sort((a, b) => a - b);
  }

  function linearTicks(maxValue, count = 5) {
    const max = Math.max(1, maxValue);
    const rawStep = max / Math.max(1, count - 1);
    const pow = 10 ** Math.floor(Math.log10(rawStep));
    const step = [1, 2, 5, 10].map((m) => m * pow).find((v) => v >= rawStep) || rawStep;
    const ticks = [];
    for (let value = 0; value <= max + step * 0.5; value += step) ticks.push(value);
    return ticks;
  }

  function integerTicks(maxValue, count = 5) {
    const max = Math.max(1, Math.ceil(maxValue));
    const rawStep = max / Math.max(1, count - 1);
    const pow = 10 ** Math.floor(Math.log10(rawStep));
    const step = Math.max(1, Math.ceil(([1, 2, 5, 10].map((m) => m * pow).find((v) => v >= rawStep) || rawStep)));
    const ticks = [];
    for (let value = 0; value <= max + step * 0.5; value += step) ticks.push(value);
    return Array.from(new Set(ticks.filter((value) => value <= max))).sort((a, b) => a - b);
  }

  function daysLogTicks(maxValue) {
    const max = Math.max(1, Math.ceil(maxValue));
    const ticks = [0.1, 1];
    for (let value = 10; value <= max; value *= 10) ticks.push(value);
    return Array.from(new Set(ticks.filter((value) => value <= max))).sort((a, b) => a - b);
  }

  function paddedTransformedDomain(minValue, maxValue, transform) {
    let minTransformed = transform(minValue);
    let maxTransformed = transform(maxValue);
    if (!Number.isFinite(minTransformed) || !Number.isFinite(maxTransformed)) {
      minTransformed = 0;
      maxTransformed = 1;
    }
    if (minTransformed > maxTransformed) {
      [minTransformed, maxTransformed] = [maxTransformed, minTransformed];
    }
    if (minTransformed === maxTransformed) {
      const span = Math.max(1, Math.abs(minTransformed) * 0.1);
      minTransformed -= span / 2;
      maxTransformed += span / 2;
    }

    const minNorm = 1 - Y_VALUE_BOTTOM_FRACTION;
    const maxNorm = 1 - Y_VALUE_TOP_FRACTION;
    const domainSpan = (maxTransformed - minTransformed) / Math.max(1e-9, maxNorm - minNorm);
    const domainMin = minTransformed - (minNorm * domainSpan);
    return {
      min: domainMin,
      max: domainMin + domainSpan,
    };
  }

  function drawPriceChart(canvas = el.priceCanvas) {
    const { ctx, width, height } = setupCanvas(canvas);
    const rows = visibleRows();
    const bg = css("--chart-bg", css("--panel", "#000"));
    const accent = css("--accent", "#ff9900");
    const green = css("--green", "#35c779");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);
    if (!rows.length) return;

    const pad = { top: 62, right: 96, bottom: 60, left: 18 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;
    const startMs = Date.parse(`${rows[0].date}T00:00:00Z`);
    const endMs = Math.max(startMs + 86400000, Date.parse(`${rows[rows.length - 1].date}T00:00:00Z`));
    const values = rows.map((r) => r.price).filter((v) => v > PRICE_FALLBACK);
    const hasNotValuedRows = rows.some((row) => isNotValued(row.price));
    const fallbackMaxPrice = firstValuedPrice();
    const rawMinPrice = hasNotValuedRows
      ? PRICE_FALLBACK
      : (values.length ? Math.min(...values) : Math.max(PRICE_FALLBACK, fallbackMaxPrice / 10));
    const rawMaxPrice = values.length ? Math.max(...values) : fallbackMaxPrice;
    const priceScaleMode = activeExportPriceScaleMode || state.priceScaleMode;
    const priceMix = activeExportPriceScaleMode ? Number(priceScaleMode === "log")
      : scaleTransitions.getMix("price", priceScaleMode);
    const usePriceLog = priceMix === 1;
    const linearDomain = paddedTransformedDomain(rawMinPrice, rawMaxPrice, (value) => Math.max(value, PRICE_FALLBACK));
    const logDomain = paddedTransformedDomain(rawMinPrice, rawMaxPrice, (value) => Math.log10(Math.max(value, PRICE_FALLBACK)));
    const minPrice = Math.max(PRICE_FALLBACK, linearDomain.min);
    const maxPrice = Math.max(minPrice + 1e-9, linearDomain.max);
    const priceRange = Math.max(1e-12, maxPrice - minPrice);
    const xFor = (row) => pad.left + ((Date.parse(`${row.date}T00:00:00Z`) - startMs) / (endMs - startMs)) * plotW;
    const yPriceScale = (value) => {
      const safeValue = Math.max(value, PRICE_FALLBACK);
      const linearY = pad.top + (1 - ((safeValue - minPrice) / priceRange)) * plotH;
      const logY = pad.top + (1 - ((Math.log10(safeValue) - logDomain.min) / (logDomain.max - logDomain.min))) * plotH;
      return linearY * (1 - priceMix) + logY * priceMix;
    };
    const xForIso = (iso) => xFor({ date: iso });

    const latest = rows[rows.length - 1];
    const yPriceValue = (value) => isNotValued(value) ? yPriceScale(PRICE_FALLBACK) : yPriceScale(value);
    const liveSpotPrice = Number(latest.spotPrice);
    const hasLiveSpot = Number.isFinite(liveSpotPrice) && liveSpotPrice > 0;
    const currentPriceY = yPriceValue(hasLiveSpot ? liveSpotPrice : latest.price);
    const yPriceTick = (value) => isNotValued(value) ? yPriceScale(PRICE_FALLBACK) : yPriceScale(value);
    const linearPriceTicks = priceLinearTicks(minPrice, maxPrice, hasNotValuedRows);
    const logPriceTicks = priceTicks(10 ** logDomain.min, 10 ** logDomain.max, hasNotValuedRows);
    const priceTickValues = priceMix === 0 ? linearPriceTicks : priceMix === 1 ? logPriceTicks
      : CHARTING.morphScaleTicks(linearPriceTicks, logPriceTicks, priceMix, yPriceTick);
    drawChartTitle(ctx, "Daily High Price", width, pad);
    drawYGrid(ctx, priceTickValues, yPriceTick, pad, plotW, plotH, fmtUsd, currentPriceY, {
      centerLabels: true,
      labelLayers: (value) => isNotValued(value) ? [
        { text: "$0", alpha: 1 - priceMix },
        { text: "Not Valued", alpha: priceMix },
      ] : null,
    });
    drawXAxisTicks(ctx, buildTimeTicks(rows, plotW), xForIso, pad, plotW, plotH, 18);
    if (state.showHalvings) drawHalvings(ctx, rows, xFor, pad.top, pad.top + plotH, "date");
    drawPriceLine(ctx, rows, xFor, yPriceValue, accent, 2.2);
    if (state.showAthMarkers) drawAthMarkers(ctx, rows, xFor, yPriceValue, pad, plotW, plotH, green);
    if (state.showAthMarkers) {
      drawLeftEdgeAthMarker(ctx, offscreenLeftAth(rows), pad.top - 10, pad, plotW, bg, green);
    }

    if (!isNotValued(latest.price) && latest.athDate >= rows[0].date) {
      const athRow = rows.find((row) => row.date === latest.athDate) || rows.reduce((best, row) => row.price >= best.price ? row : best, rows[0]);
      ctx.fillStyle = green;
      const athMarkerX = Math.max(pad.left + 5, Math.min(pad.left + plotW, xFor(athRow)));
      const athPointY = Math.max(pad.top + 4, Math.min(pad.top + plotH, yPriceScale(athRow.price)));
      const triangleTopY = athPointY - 18;
      const priceLabelY = triangleTopY - 1;
      const labelOnRight = shouldPlaceCurrentAthLabelRight(ctx, athMarkerX, athRow.price, athRow.date);
      const priceLabelX = labelOnRight ? athMarkerX + 8 : athMarkerX - 8;
      ctx.beginPath();
      ctx.moveTo(athMarkerX, athPointY - 10);
      ctx.lineTo(athMarkerX - 4, triangleTopY);
      ctx.lineTo(athMarkerX + 4, triangleTopY);
      ctx.closePath();
      ctx.fill();
      ctx.save();
      ctx.font = CURRENT_ATH_LABEL_FONT;
      ctx.textAlign = labelOnRight ? "left" : "right";
      ctx.textBaseline = "top";
      ctx.lineJoin = "round";
      ctx.strokeStyle = bg;
      ctx.lineWidth = 5;
      ctx.strokeText(fmtCurrentPrice(athRow.price), priceLabelX, priceLabelY);
      ctx.fillStyle = green;
      ctx.fillText(fmtCurrentPrice(athRow.price), priceLabelX, priceLabelY);
      ctx.restore();
    }
    if (state.showAthLabels) {
      const priceCycles = filteredCompletedAthLabels(completedAthCycles(rows), "athDate", latest.athDate)
        .filter((cycle) => {
          const x = xFor({ date: cycle.athDate });
          const y = yPriceScale(cycle.athPrice);
          return Number.isFinite(x) && Number.isFinite(y)
            && x >= pad.left && x <= pad.left + plotW
            && y >= pad.top && y <= pad.top + plotH;
        });
      const priceLabelBoxes = [];
      const drawablePriceCycles = usePriceLog ? priceCycles : [...priceCycles].sort((a, b) => b.athPrice - a.athPrice);
      drawablePriceCycles.forEach((cycle) => {
        const x = xFor({ date: cycle.athDate });
        const peakY = yPriceScale(cycle.athPrice);
        const y = peakY - 4;
        if (!Number.isFinite(x) || !Number.isFinite(peakY) || !Number.isFinite(y)) return;
        if (x < pad.left || x > pad.left + plotW || peakY < pad.top || peakY > pad.top + plotH) return;
        const label = fmtCurrentPrice(cycle.athPrice);
        const labelX = x + 4;
        if (!usePriceLog) {
          ctx.save();
          ctx.font = ATH_LABEL_FONT;
          const textWidth = ctx.measureText(label).width;
          ctx.restore();
          const box = {
            left: labelX - textWidth - 4,
            right: labelX + 4,
            top: y - 15,
            bottom: y + 3,
          };
          if (priceLabelBoxes.some((existing) => boxesOverlap(box, existing))) return;
          priceLabelBoxes.push(box);
        }
        drawOutlinedText(ctx, label, labelX, y, {
          align: "right",
          baseline: "bottom",
        });
      });
    }
    drawCurrentValueLabel(ctx, fmtCurrentPrice(hasLiveSpot ? liveSpotPrice : latest.price), currentPriceY, width, pad);
  }

  function drawDaysChart(canvas = el.daysCanvas) {
    const { ctx, width, height } = setupCanvas(canvas);
    const rows = visibleRows();
    const bg = css("--chart-bg", css("--panel", "#000"));
    const accent = css("--accent", "#ff9900");
    const green = css("--green", "#35c779");
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);
    if (!rows.length) return;

    const pad = { top: 62, right: 86, bottom: 60, left: 18 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;
    const startMs = Date.parse(`${rows[0].date}T00:00:00Z`);
    const endMs = Math.max(startMs + 86400000, Date.parse(`${rows[rows.length - 1].date}T00:00:00Z`));
    const minVisibleDays = Math.min(...rows.map((r) => r.daysSinceAth));
    const maxVisibleDays = Math.max(...rows.map((r) => r.daysSinceAth));
    const maxDays = Math.max(6, maxVisibleDays);
    const daysScaleMode = activeExportDaysScaleMode || state.daysScaleMode;
    const daysMix = activeExportDaysScaleMode ? Number(daysScaleMode === "log")
      : scaleTransitions.getMix("days", daysScaleMode);
    const daysLogMin = 0.1;
    const logTransform = (value) => Math.log10(Math.max(daysLogMin, Number(value) || 0));
    // Both endpoint domains retain the existing baseline for all-zero opening frames.
    const domainMax = maxVisibleDays === 0 ? 1 : Math.max(0, maxVisibleDays);
    const linearDomain = paddedTransformedDomain(Math.max(0, minVisibleDays), domainMax, (value) => Math.max(0, Number(value) || 0));
    const logDomain = paddedTransformedDomain(Math.max(0, minVisibleDays), domainMax, logTransform);
    const daysRange = Math.max(1e-9, linearDomain.max - linearDomain.min);
    const xFor = (row) => pad.left + ((Date.parse(`${row.date}T00:00:00Z`) - startMs) / (endMs - startMs)) * plotW;
    const yFor = (value) => {
      const safeValue = Math.max(0, Number(value) || 0);
      const linearY = pad.top + (1 - ((safeValue - linearDomain.min) / daysRange)) * plotH;
      const logY = pad.top + (1 - ((logTransform(safeValue) - logDomain.min) / (logDomain.max - logDomain.min))) * plotH;
      return linearY * (1 - daysMix) + logY * daysMix;
    };
    const xForIso = (iso) => xFor({ date: iso });

    const latest = rows[rows.length - 1];
    const currentDaysY = yFor(latest.daysSinceAth);
    const linearDaysTicks = integerTicks(maxDays, 5);
    // The logarithmic 0.1 baseline represents zero days; share its label with LIN zero.
    const logDaysTicks = daysLogTicks(maxDays).map((value) => value === daysLogMin ? 0 : value);
    const daysTickValues = daysMix === 0 ? linearDaysTicks : daysMix === 1 ? logDaysTicks
      : CHARTING.morphScaleTicks(linearDaysTicks, logDaysTicks, daysMix, yFor);
    drawChartTitle(ctx, "Days Since ATH", width, pad);
    drawYGrid(
      ctx,
      daysTickValues,
      yFor,
      pad,
      plotW,
      plotH,
      (value) => Math.round(value).toLocaleString("en-US"),
      currentDaysY,
      { centerLabels: true },
    );
    drawXAxisTicks(ctx, buildTimeTicks(rows, plotW), xForIso, pad, plotW, plotH, 18);
    if (state.showHalvings) drawHalvings(ctx, rows, xFor, pad.top, pad.top + plotH, "date");
    const colors = chartColors();
    for (let i = 4; i >= 1; i -= 1) {
      const alpha = colors.isLight ? 0.08 * i : 0.09 * i;
      const halo = colors.isLight ? `rgba(255,255,255,${alpha})` : `rgba(0,0,0,${alpha})`;
      drawLine(ctx, rows, xFor, yFor, "daysSinceAth", halo, 2 + i);
    }
    drawLine(ctx, rows, xFor, yFor, "daysSinceAth", accent, 2.2);
    if (state.showAthMarkers) drawAthResetMarkers(ctx, rows, xFor, yFor, pad, plotW, plotH, green);
    if (state.showAthMarkers) {
      drawLeftEdgeAthMarker(ctx, offscreenLeftAth(rows), pad.top + plotH + 10, pad, plotW, bg, green, { labelMode: "date" });
    }

    const athDate = latest.athDate;
    if (!isNotValued(latest.price) && athDate >= rows[0].date && athDate <= latest.date) {
      const x = xFor({ date: athDate });
      ctx.fillStyle = green;
      const safeX = Math.max(pad.left + 5, Math.min(pad.left + plotW, x));
      const resetPointY = pad.top + plotH;
      const triangleBottomY = resetPointY + 14;
      const daysLabelY = triangleBottomY + 3;
      const labelOnRight = shouldPlaceCurrentAthLabelRight(ctx, safeX, latest.athPrice, athDate);
      const daysLabelX = labelOnRight ? safeX + 8 : safeX - 8;
      ctx.beginPath();
      ctx.moveTo(safeX, resetPointY + 6);
      ctx.lineTo(safeX - 4, triangleBottomY);
      ctx.lineTo(safeX + 4, triangleBottomY);
      ctx.closePath();
      ctx.fill();
      ctx.save();
      ctx.font = ATH_LABEL_FONT;
      ctx.textAlign = labelOnRight ? "left" : "right";
      ctx.textBaseline = "bottom";
      ctx.lineJoin = "round";
      ctx.strokeStyle = bg;
      ctx.lineWidth = 5;
      ctx.strokeText(fmtDate(athDate), daysLabelX, daysLabelY);
      ctx.fillStyle = green;
      ctx.fillText(fmtDate(athDate), daysLabelX, daysLabelY);
      ctx.restore();
    }
    if (state.showAthLabels) {
      filteredCompletedAthLabels(completedAthCycles(rows), "resetDate", latest.athDate).forEach((cycle) => {
        const x = xFor({ date: cycle.resetDate });
        const peakY = yFor(cycle.days);
        const y = peakY - (plotH * 0.012);
        if (!Number.isFinite(x) || !Number.isFinite(peakY) || !Number.isFinite(y)) return;
        if (x < pad.left || x > pad.left + plotW || peakY < pad.top || peakY > pad.top + plotH) return;
        drawOutlinedText(ctx, cycle.days.toLocaleString("en-US"), x + 4, y, {
          align: "right",
          baseline: "bottom",
        });
      });
    }
    drawCurrentValueLabel(ctx, latest.daysSinceAth.toLocaleString("en-US"), currentDaysY, width, pad);
  }

  function updateLivePriceChips() {
    const published = state.rows[state.rows.length - 1];
    const quote = selectedDaysSpotQuote();
    const endpoint = liveViewAllowed() ? currentLiveRows().at(-1) : published;
    const height = Number(endpoint?.height);
    const hasHeight = Number.isFinite(height) && height > 0;
    const heightText = hasHeight ? height.toLocaleString("en-US") : "-";
    const spotPrice = quote?.price || published?.snapshotPrice || published?.price;
    if (el.spotChip) {
      el.spotChip.querySelector(".chip-value").textContent = fmtUsd(spotPrice);
      const live = Boolean(quote && spotFeed?.isLive?.(quote));
      el.spotChip.querySelector(".chip-spot-status").dataset.kind = live ? "live" : "stale";
      el.spotChip.dataset.live = live ? "true" : "false";
      el.spotChip.title = quote
        ? `${live ? "Green" : "Gray"} dot: ${quote.source} BTC/USD spot last received ${new Date(quote.at).toLocaleString()}${live ? "" : "; no quote arrived in the last 60 seconds"}. Published history runs through ${published?.date || "an unknown date"}.`
        : `Gray dot: BTC/USD from the published snapshot at ${published?.timestamp || "an unknown time"}.`;
    }
    if (quote && updatedTimeZoneChip) {
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: state.timeZone || "UTC", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
        timeZoneName: "short",
      }).formatToParts(new Date(quote.at));
      const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
      updatedTimeZoneChip.setText(`${values.year}-${values.month}-${values.day} `
        + `${values.hour}:${values.minute}:${values.second} (${values.timeZoneName || state.timeZone || "UTC"})`
        + ` | ${heightText}`);
    } else if (updatedTimeZoneChip) {
      updatedTimeZoneChip.setUpdated(published?.timestamp || published?.date || "", {
        includeHeight: hasHeight, height,
      });
    } else if (el.updatedKpi) {
      el.updatedKpi.textContent = published?.timestamp || "-";
    }
    const updated = document.getElementById("chipUpdated");
    if (updated) {
      const priceTime = quote ? `BTC/USD quote received at ${new Date(quote.at).toISOString()}.`
        : `Published price snapshot at ${published?.timestamp || "an unknown time"} UTC.`;
      updated.title = endpoint?.blockSource
        ? `${priceTime} ${endpoint.blockSource} ${heightText} mined at ${new Date(endpoint.minedAt).toISOString()}.`
        : `${priceTime} Block ${heightText} from the daily price publication.`;
    }
  }

  function syncControls() {
    const selected = state.rows[findIndex(state.currentIso, "floor")] || state.rows[state.rows.length - 1];
    const latest = liveViewAllowed() ? currentLiveRows().at(-1) : selected;
    if (!latest) return;
    updateLivePriceChips();
    el.dailyHighKpi.textContent = fmtUsd(latest.price);
    const dailyHighChip = document.getElementById("chipDailyHigh");
    if (dailyHighChip) {
      const observed = liveViewAllowed() && observedSpotHigh?.day === latest.date;
      const source = observed && observedSpotHigh.candle;
      dailyHighChip.dataset.candle = source || "";
      dailyHighChip.title = observed
        ? "Provisional UTC high from published data and observed quotes" + (source ? " including the " + source + " daily candle." : ".")
        : "Daily high from the published price snapshot.";
    }
    if (isNotValued(latest.price)) {
      el.athKpi.textContent = "None";
      el.drawdownKpi.textContent = "None";
    } else {
      el.athKpi.textContent = `${fmtUsd(latest.athPrice)} on ${fmtDate(latest.athDate)}`;
      const valuePrice = latest.spotPrice || latest.snapshotPrice || latest.price;
      const dd = latest.athPrice > PRICE_FALLBACK ? ((valuePrice - latest.athPrice) / latest.athPrice) * 100 : NaN;
      el.drawdownKpi.textContent = fmtPct(dd);
    }
    el.daysKpi.textContent = latest.daysSinceAth.toLocaleString("en-US");
    el.startInput.min = state.rows[0].date;
    el.startInput.max = state.endIso;
    el.startInput.value = state.startIso;
    el.endInput.min = state.startIso;
    el.endInput.max = state.rows[state.rows.length - 1].date;
    el.endInput.value = state.endIso;
    const startBtnValue = el.startBtn.querySelector("span");
    const endBtnValue = el.endBtn.querySelector("span");
    if (startBtnValue) {
      startBtnValue.textContent = fmtShortDate(state.startIso);
      startBtnValue.classList.remove("date-range-btn-placeholder");
    }
    if (endBtnValue) {
      endBtnValue.textContent = fmtShortDate(state.endIso);
      endBtnValue.classList.remove("date-range-btn-placeholder");
    }
    const days = Math.max(1, dayDiff(state.startIso, state.endIso) + 1);
    if (document.activeElement !== el.rangeDaysInput) el.rangeDaysInput.value = days.toLocaleString("en-US");
    el.speedBtn.textContent = `${state.speed}x`;
    syncChartModeControls();
    window.WSBDashboardComponents.syncScaleButtonGroup(el.priceScaleButtons, state.priceScaleMode, { buttonSelector: "[data-price-scale]" });
    window.WSBDashboardComponents.syncScaleButtonGroup(el.daysScaleButtons, state.daysScaleMode, { buttonSelector: "[data-days-scale]" });
    [[el.priceScaleButtons, state.priceScaleMode], [el.daysScaleButtons, state.daysScaleMode]].forEach(([group, mode]) => {
      group?.querySelectorAll("button").forEach((button) => {
        button.title = `Switch to ${mode === "log" ? "linear" : "logarithmic"} scale`;
      });
    });
    if (el.athLabelsToggle) el.athLabelsToggle.checked = state.showAthLabels;
    if (el.athMarkersToggle) el.athMarkersToggle.checked = state.showAthMarkers;
    if (el.halvingsToggle) el.halvingsToggle.checked = state.showHalvings;
    el.playBtn.disabled = state.playing;
    el.playBtn.classList.toggle("is-playing", state.playing);
    el.playBtn.setAttribute("aria-pressed", state.playing ? "true" : "false");
    el.pauseBtn.disabled = !state.playing;
    el.pauseBtn.classList.toggle("is-paused", dateRangePlaybackState.hasSession && !state.playing);
    el.stopBtn.disabled = !dateRangePlaybackState.hasSession && !state.playing;
    el.stopBtn.classList.remove("is-active");
    syncDownloadSettingsButtons();
    el.reset.disabled = state.preset === "full"
      && state.startIso === state.rows[0].date
      && state.endIso === state.rows[state.rows.length - 1].date
      && state.currentIso === state.endIso
      && state.speed === 1
      && state.chartMode === "both"
      && state.priceScaleMode === "log"
      && state.daysScaleMode === "linear"
      && state.showAthLabels
      && state.showAthMarkers
      && state.showHalvings;
    document.querySelectorAll("[data-range-preset]").forEach((btn) => btn.classList.toggle("is-active", btn.dataset.rangePreset === state.preset));
    const { startIndex: startIdx, endIndex: endIdx, maxIndex } = getCurrentRangeIndices();
    const maxIdx = Math.max(1, maxIndex);
    const startPct = indexPercent(startIdx);
    const endPct = indexPercent(endIdx);
    if (el.sliderWrap) {
      el.sliderWrap.style.setProperty("--slider-start", `${startPct}%`);
      el.sliderWrap.style.setProperty("--slider-end", `${endPct}%`);
      el.sliderWrap.style.setProperty("--available-start", "0%");
      el.sliderWrap.style.setProperty("--available-end", "100%");
    }
    if (el.startSlider && el.endSlider) {
      el.startSlider.max = String(maxIdx);
      el.endSlider.max = String(maxIdx);
      el.startSlider.value = String(startIdx);
      el.endSlider.value = String(endIdx);
    }
    if (el.selection) {
      const showRemaining = dateRangePlaybackState.hasSession || dateRangeEndSliderScrubState.active;
      const targetPct = indexPercent(dateRangePlaybackState.targetEndIndex || endIdx);
      el.selection.classList.toggle("active", showRemaining && targetPct > endPct);
      el.selection.style.left = `${endPct}%`;
      el.selection.style.right = `calc(100% - ${targetPct}%)`;
    }
  }

  function render() {
    if (!state.rows.length) return;
    normalizeState();
    syncControls();
    const showPrice = state.chartMode !== "days";
    const showDays = state.chartMode !== "price";
    if (showPrice) drawPriceChart();
    if (showDays) drawDaysChart();
    saveState();
  }

  function syncChartModeControls() {
    window.WSBDashboardComponents.setTwoPanelMode({
      mode: state.chartMode,
      leftValue: "price",
      rightValue: "days",
      activeClass: "is-selected",
      selectedClass: "is-selected",
      buttonSelector: "[data-chart-mode]",
      group: el.chartModeButtons,
      grid: el.chartGrid,
      leftPanel: el.pricePanel,
      rightPanel: el.daysPanel,
      leftOnlyClass: "is-price-only",
      rightOnlyClass: "is-days-only",
    });
  }

  function setSettingsMenuOpen(open) {
    window.WSBDashboardComponents.setFloatingMenuOpen({
      menu: el.settingsMenu,
      button: el.settingsBtn,
      onOpen: syncDownloadSettingsControls,
    }, open);
  }

  function constrainDownloadSettingsMenuToViewport() {
    window.WSBDashboardComponents.constrainFloatingMenuToViewport(el.settingsMenu);
  }

  function syncDownloadSettingsButtons() {
    syncDownloadSettingsControls();
  }

  function syncExpandedState() {
    const expanded = document.body.classList.contains("days-since-ath-dashboard-expanded");
    el.expandBtn?.classList.toggle("is-expanded", expanded);
    el.expandBtn?.setAttribute("aria-pressed", expanded ? "true" : "false");
    el.expandBtn?.setAttribute("aria-label", expanded ? "Shrink video layout" : "Expand video layout");
    el.expandBtn?.setAttribute("title", expanded ? "Shrink video layout" : "Expand video layout");
  }

  function setDashboardExpandedMode(expanded) {
    document.body.classList.toggle("days-since-ath-dashboard-expanded", !!expanded);
    syncExpandedState();
    try {
      window.parent?.postMessage({ type: "wsb-days-since-ath-dashboard-expanded", expanded: !!expanded }, window.location.origin);
    } catch (_) {
      // Ignore parent messaging failures.
    }
    requestAnimationFrame(() => {
      render();
      requestAnimationFrame(render);
    });
  }

  function toggleExpandedLayout() {
    setDashboardExpandedMode(!document.body.classList.contains("days-since-ath-dashboard-expanded"));
  }

  function renderDateRangeDownloadButtonProgress(progress = 0) {
    window.WSBDashboardExport.renderProgress(el.downloadBtn, progress);
    syncDownloadSettingsDownloadButton();
  }

  function resetDateRangeDownloadButton() {
    if (!el.downloadBtn) return;
    const canDownload = canUseDeterministicWebCodecsExport();
    el.downloadBtn.classList.remove("is-exporting", "is-canceling");
    el.downloadBtn.disabled = !canDownload;
    el.downloadBtn.setAttribute("aria-label", "Download date range animation");
    el.downloadBtn.setAttribute("title", canDownload ? "Download animation" : "Animation download requires WebCodecs support");
    el.downloadBtn.textContent = "↓";
    syncDownloadSettingsDownloadButton();
  }

  function syncDownloadSettingsDownloadButton() {
    if (!el.settingsDownloadBtn) return;
    const canDownload = canUseDeterministicWebCodecsExport();
    el.settingsDownloadBtn.classList.toggle("is-stop-download", isDateRangeExporting);
    el.settingsDownloadBtn.disabled = !isDateRangeExporting && !canDownload;
    el.settingsDownloadBtn.textContent = isDateRangeExporting ? "Stop Download" : "Download Animation";
    el.settingsDownloadBtn.setAttribute("title", canDownload ? "Download animation" : "Animation download requires WebCodecs support");
  }

  function requestExportCancel() {
    if (!isDateRangeExporting) return;
    dateRangeExportCancelRequested = true;
    el.downloadBtn?.classList.add("is-canceling");
    syncDownloadSettingsDownloadButton();
  }

  function broadcastExportActive(active) {
    try {
      window.dateRangeExportActive = !!active;
      window.wsbDashboardExportActive = !!active;
      if (window.parent && window.parent !== window) {
        window.parent.postMessage({ type: "wsb-days-since-ath-date-range-export-active", active: !!active }, window.location.origin);
      }
    } catch (_) {}
  }

  async function waitForExportFonts() {
    if (!exportSerifReady) {
      exportSerifReady = new FontFace("WSB ATH Serif", `url("${EXPORT_SERIF_URL}")`).load()
        .then((face) => document.fonts.add(face))
        .catch((error) => { exportSerifReady = null; throw error; });
    }
    await Promise.all([window.WSBDashboardExportBranding.ready(), exportSerifReady]);
  }

  // The notebook uses a 1920 × 1080 composition, not the interactive chart's
  // axes and gutters. All coordinates below are logical pixels at that size.
  function getExportSnapshot() {
    return { rows: state.rows, startIso: state.startIso, endIso: state.currentIso || state.endIso,
      startIndex: Math.max(0, findIndex(state.startIso, "ceil")),
      showHalvings: state.showHalvings, showAthLabels: state.showAthLabels, showAthMarkers: state.showAthMarkers };
  }

  function drawExportFrame(index, settings, canvas, options = {}) {
    const snapshot = options.snapshot || getExportSnapshot();
    const output = getDownloadDimensions(settings);
    const logical = getDownloadDimensions(getExportReferenceLayoutSettings(settings));
    const { width, height } = logical;
    canvas.width = output.width;
    canvas.height = output.height;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(output.width / width, 0, 0, output.height / height, 0, 0);
    const branding = window.WSBDashboardExportBranding;
    const light = settings.theme === "light";
    const bg = light ? "#ffffff" : "#000000";
    const fg = light ? "#111111" : "#ffffff";
    const muted = light ? "#555555" : "#d3d3d3";
    const orange = "#ff9900", green = "#469b54";
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, width, height);
    const source = options.liveRows || snapshot.rows;
    const start = snapshot.startIndex;
    const rows = source.slice(start, Math.max(start, index) + 1);
    if (source.length > snapshot.rows.length && index === snapshot.rows.length - 1) rows.push(source[source.length - 1]);
    if (!rows.length) return;
    const latest = rows[rows.length - 1];
    const compact = width <= height;
    const margin = compact ? 30 : 54;
    const footerHeight = compact ? getExportLayoutMetrics(getExportReferenceLayoutSettings(settings)).footerHeight : 122;
    const chartTop = compact ? 268 : 145;
    const chartBottom = height - footerHeight - 7;
    const gap = compact ? 28 : 38;
    const plotWidth = width - margin * 2;
    const both = settings.chartMode === "both";
    const panelWidth = both && !compact ? (plotWidth - gap) / 2 : plotWidth;
    const panelHeight = both && compact ? (chartBottom - chartTop - gap) / 2 : chartBottom - chartTop;
    const shortDate = (iso) => {
      const date = new Date(`${iso}T00:00:00Z`);
      return `${MONTH_SHORT[date.getUTCMonth()]} ${date.getUTCDate()}, ${date.getUTCFullYear()}`;
    };
    const priceText = (value, decimals = value < 1000 ? 2 : 0) => isNotValued(value) ? "Not Valued"
      : value < 1 ? `${(value * 100).toFixed(3)}¢`
        : `$${value.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}`;
    function text(label, x, y, size, color = fg, align = "left", serif = false) {
      ctx.font = serif ? `400 ${size}px "WSB ATH Serif", serif` : `400 ${size}px "WSB Export DejaVu", sans-serif`;
      ctx.textAlign = align;
      ctx.textBaseline = "alphabetic";
      ctx.fillStyle = color;
      ctx.fillText(label, x, y);
    }
    function triangle(x, y, up) {
      ctx.fillStyle = green;
      ctx.beginPath();
      ctx.moveTo(x, y + (up ? -6 : 6));
      ctx.lineTo(x - 6, y + (up ? 6 : -6));
      ctx.lineTo(x + 6, y + (up ? 6 : -6));
      ctx.closePath(); ctx.fill();
    }
    const currentPrice = Number(latest.spotPrice) > 0 ? latest.spotPrice : latest.price;
    const drawdown = isNotValued(latest.price) ? "N/A" : `${((currentPrice / latest.athPrice - 1) * 100).toFixed(2)}%`;
    const kpis = [
      ["All Time High (BTCUSD)", priceText(latest.athPrice)],
      ["Daily High (BTCUSD)", priceText(latest.price, 2)],
      ["Drawdown from ATH", drawdown],
      ["Days Since ATH", latest.daysSinceAth.toLocaleString("en-US")],
    ];
    kpis.forEach(([label, value], i) => {
      const x = compact ? width / 2 * (i % 2 + 1) - margin : [504, 948, 1428, 1866][i];
      const y = compact ? 45 + Math.floor(i / 2) * 125 : 53;
      const labelSize = compact ? 29 : 30.667;
      text(label, x, y, labelSize, fg, "right", true);
      if (i === 0) {
        const labelWidth = ctx.measureText(label).width;
        triangle(x - labelWidth - 17, y - 12, false);
      }
      // Long tiny-price / Not Valued strings stay within their own KPI column.
      const maxWidth = compact ? width / 2 - margin * 2 : 440;
      ctx.font = '400 64px "WSB Export DejaVu", sans-serif';
      const valueSize = Math.min(64, 64 * maxWidth / Math.max(1, ctx.measureText(value).width));
      text(value, x, y + 65, valueSize, fg, "right");
    });

    const cycles = completedAthCycles(rows);
    const rowByDate = new Map(rows.map((row) => [row.date, row]));
    function panel(kind, x, y) {
      const w = panelWidth, h = panelHeight;
      const price = kind === "price";
      const scale = price ? settings.leftScale : settings.rightScale;
      // Notebook frame limits: x = [-.01, 1.01], y = [-.025, 1.068].
      const left = x + w / 102, spanX = w / 1.02;
      // Compact panels still reserve room for the header, peak labels and
      // the ATH date; percentage-only insets clip these in square exports.
      const topInset = Math.max(49, h * .068 / 1.093);
      const bottomInset = Math.max(19, h * .025 / 1.093);
      const baseline = y + h - bottomInset, spanY = h - topInset - bottomInset;
      const minX = price ? rows[0].height : Date.parse(rows[0].date);
      const firstValued = snapshot.rows.find((row) => !isNotValued(row.price)) || latest;
      const maxX = Math.max(minX + (price ? 1 : 86400000),
        price ? Math.max(latest.height, firstValued.height) : Math.max(Date.parse(latest.date), Date.parse(firstValued.date)));
      const xValue = (value) => left + (value - minX) / (maxX - minX) * spanX;
      const xRow = (row) => xValue(price ? row.height : Date.parse(row.date));
      // The reference's pre-market baseline is a display floor only; published
      // prices and ATH calculations retain their existing model semantics.
      const exportPrice = (row) => isNotValued(row.price) ? .0005 : row.price;
      const minPrice = Math.min(...rows.map(exportPrice));
      const maxPrice = Math.max(...rows.map(exportPrice), isNotValued(latest.price) ? firstValued.price : 0, minPrice * 1.01);
      const maxDays = Math.max(1, ...rows.map((row) => row.daysSinceAth));
      const yPrice = (value, mode = scale) => baseline - spanY * (mode === "log"
        ? Math.log(value / minPrice) / Math.log(maxPrice / minPrice)
        : (value - minPrice) / (maxPrice - minPrice));
      const yDays = (value) => baseline - spanY * (scale === "log"
        ? Math.log10(Math.max(.1, value) / .1) / Math.log10(Math.max(1, maxDays) / .1) : value / maxDays);
      const outlineLabel = (label, px, py, color = muted) => {
        ctx.font = '400 13px "WSB Export DejaVu", sans-serif';
        ctx.textAlign = "right"; ctx.textBaseline = "alphabetic";
        const labelWidth = ctx.measureText(label).width;
        px = Math.max(x + labelWidth + 4, Math.min(x + w - 4, px));
        py = Math.max(y + 45, py);
        ctx.strokeStyle = bg; ctx.lineWidth = 5; ctx.lineJoin = "round";
        ctx.strokeText(label, px, py); ctx.fillStyle = color; ctx.fillText(label, px, py);
      };
      ctx.save();
      ctx.beginPath(); ctx.rect(x, y + 32, w, h - 32); ctx.clip();
      if (snapshot.showHalvings) {
        HALVINGS.forEach((halving) => {
          if (halving.date < rows[0].date || halving.date > latest.date) return;
          const hx = xValue(price ? halving.height : Date.parse(halving.date));
          ctx.strokeStyle = fg; ctx.lineWidth = 1.2; ctx.setLineDash([4, 3]);
          ctx.beginPath(); ctx.moveTo(hx, baseline); ctx.lineTo(hx, price ? yPrice(exportPrice(rowByDate.get(halving.date) || latest)) : baseline - spanY * 1.02); ctx.stroke();
          ctx.setLineDash([]);
        });
      }
      function line(color, weight, yFor, valued = null) {
        ctx.strokeStyle = color; ctx.lineWidth = weight; ctx.lineJoin = "round"; ctx.lineCap = "round";
        ctx.beginPath(); let started = false;
        rows.forEach((row) => {
          if (valued !== null && !isNotValued(row.price) !== valued) { started = false; return; }
          const px = xRow(row), py = yFor(row);
          if (started) ctx.lineTo(px, py); else { ctx.moveTo(px, py); started = true; }
        });
        ctx.stroke();
        if (rows.length === 1) { ctx.fillStyle = color; ctx.beginPath(); ctx.arc(xRow(rows[0]), yFor(rows[0]), weight / 2, 0, 2 * Math.PI); ctx.fill(); }
      }
      if (price) {
        line(light ? "#cccccc" : "#2d2d2d", 2.1, (row) => yPrice(exportPrice(row), scale === "log" ? "linear" : "log"), true);
        line(orange, 2.1, (row) => yPrice(exportPrice(row)), true);
        line(orange, 2.7, (row) => yPrice(exportPrice(row)), false);
      } else line(orange, 2.7, (row) => yDays(row.daysSinceAth));
      if (price && snapshot.showHalvings) {
        HALVINGS.forEach((halving) => {
          if (halving.date < rows[0].date || halving.date > latest.date) return;
          ctx.save(); ctx.translate(xValue(halving.height) - 13, baseline - 3); ctx.rotate(-Math.PI / 2);
          text(halving.label, 0, 0, 19); ctx.restore();
        });
      }
      if (snapshot.showAthLabels) {
        const labels = price ? filteredCompletedAthLabels(cycles, "athDate", latest.athDate) : cycles;
        const boxes = [];
        labels.forEach((cycle) => {
          const row = rowByDate.get(price ? cycle.athDate : cycle.resetDate);
          if (!row) return;
          const px = xRow(row), py = (price ? yPrice(cycle.athPrice) : yDays(cycle.days)) - 10;
          const label = price ? priceText(cycle.athPrice) : String(cycle.days);
          ctx.font = '400 13px "WSB Export DejaVu", sans-serif';
          const box = { left: px - ctx.measureText(label).width, right: px, top: py - 13, bottom: py + 2 };
          if (boxes.some((other) => boxesOverlap(box, other))) return;
          boxes.push(box); outlineLabel(label, px, py);
        });
      }
      if (snapshot.showAthMarkers && !isNotValued(latest.price)) {
        const ath = rowByDate.get(latest.athDate);
        if (ath) {
          triangle(xRow(ath), price ? baseline - spanY * 1.017 : baseline + spanY * .01, !price);
          if (!price) outlineLabel(shortDate(latest.athDate), xRow(ath) - spanX * .012, baseline + 13, green);
        }
      }
      ctx.restore();
      ctx.strokeStyle = fg; ctx.lineWidth = 1.2; ctx.strokeRect(x, y, w, h);
      if (price) {
        text("BTCUSD", x + 9, y + 25, 19);
        text("LOG", x + 92, y + 25, 19, scale === "log" ? orange : "#555555");
        text("LINEAR", x + 137, y + 25, 19, scale === "linear" ? orange : "#555555");
        text(`BLOCK HEIGHT: ${Math.round(latest.height)}`, x + w - 9, y + 25, 19, fg, "right");
      } else {
        text(scale === "log" ? "DAYS SINCE ATH · LOG" : "DAYS SINCE ATH", x + 9, y + 25, 19);
        text(shortDate(latest.date).toUpperCase(), x + w - 9, y + 25, 19, fg, "right");
      }
    }
    if (settings.chartMode !== "right") panel("price", margin, chartTop);
    if (settings.chartMode !== "left") panel("days", margin + (both && !compact ? panelWidth + gap : 0), chartTop + (both && compact ? panelHeight + gap : 0));
    branding.drawFooter(ctx, "days_since_ath", { width, height, footerHeight }, settings);
  }

  async function encodeAnimationVideo(settings, frameIndices, snapshot = getExportSnapshot()) {
    const { width, height } = getDownloadDimensions(settings);
    const exportCanvas = document.createElement("canvas");
    const finalIndex = frameIndices[frameIndices.length - 1];
    const lastHistoricalFrame = frameIndices.reduce((last, index, frame) => index !== finalIndex ? frame : last, -1);
    const liveFinalStart = finalIndex === snapshot.rows.length - 1
      ? Math.max(settings.endFrameHold ? DATE_RANGE_EXPORT_START_HOLD_SECONDS * DATE_RANGE_EXPORT_VIDEO_FPS : 0,
        lastHistoricalFrame + 1) : -1;
    let finalLiveRows = null;
    const blob = await window.WSBDashboardExport.encodeVideo({
      canvas: exportCanvas,
      width,
      height,
      fps: DATE_RANGE_EXPORT_VIDEO_FPS,
      settings,
      frames: frameIndices,
      title: "Days Since ATH",
      renderFrame: (index, _canvas, frame) => {
        if (liveFinalStart >= 0 && frame >= liveFinalStart) {
          if (!finalLiveRows) {
            // Hold the same quote, high and block through the final motion frame and pause.
            finalLiveRows = latestRows(snapshot.rows);
          }
          drawExportFrame(index, settings, exportCanvas, { liveRows: finalLiveRows, snapshot });
        } else {
          drawExportFrame(index, settings, exportCanvas, { snapshot });
        }
      },
      isCanceled: () => dateRangeExportCancelRequested,
      onProgress: renderDateRangeDownloadButtonProgress,
    });
    if (!blob && !dateRangeExportCancelRequested) throw new Error("Video encoding is unavailable for the selected settings in this browser.");
    return blob;
  }

  function downloadBlob(blob, settings, snapshot = getExportSnapshot()) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const charts = settings.chartMode === "both" ? "both" : settings.chartMode === "left" ? "price" : "days";
    link.download = `days-since-ath-${charts}-${snapshot.startIso}-${snapshot.endIso}.${window.WSBDashboardExport.videoExtension(blob)}`;
    link.href = url;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function downloadImage() {
    if (isDateRangeExporting || !state.rows.length) return;
    const button = document.getElementById("downloadImageBtn");
    button.disabled = true;
    try {
      const settings = { ...normalizeDownloadSettings(readDownloadSettingsControls()), quality: "2160" };
      const snapshot = getExportSnapshot();
      const index = Math.max(0, findIndex(snapshot.endIso, "floor"));
      scaleTransitions.finish();
      await waitForExportFonts();
      const canvas = document.createElement("canvas");
      const liveRows = index === snapshot.rows.length - 1
        ? latestRows(snapshot.rows)
        : null;
      drawExportFrame(index, settings, canvas, { liveRows, snapshot });
      const charts = settings.chartMode === "both" ? "both" : settings.chartMode === "left" ? "price" : "days";
      await window.WSBDashboardExport.downloadPng(canvas, `days-since-ath-${charts}-${snapshot.startIso}-${snapshot.endIso}.png`);
    } catch (error) {
      console.error("Unable to export Days Since ATH image.", error);
      window.alert?.(error?.message || "Unable to export image.");
    } finally {
      button.disabled = false;
    }
  }

  async function downloadDateRangeAnimation() {
    if (isDateRangeExporting) {
      requestExportCancel();
      return;
    }
    if (!canUseDeterministicWebCodecsExport()) {
      resetDateRangeDownloadButton();
      updateDownloadEstimates();
      return;
    }
    if (!state.rows.length) return;
    const settings = normalizeDownloadSettings(readDownloadSettingsControls());
    downloadSettings = settings;
    persistDownloadSettingsFromControls();
    const snapshot = getExportSnapshot();
    const startIndex = snapshot.startIndex;
    const endIndex = Math.max(startIndex, findIndex(snapshot.endIso, "floor"));
    const frameIndices = buildExportFrameIndices(startIndex, endIndex, Number(settings.fps), settings.endFrameHold);
    scaleTransitions.finish();
    render();
    isDateRangeExporting = true;
    dateRangeExportCancelRequested = false;
    broadcastExportActive(true);
    renderDateRangeDownloadButtonProgress(0);
    try {
      await waitForExportFonts();
      const blob = await encodeAnimationVideo(settings, frameIndices, snapshot);
      if (blob && !dateRangeExportCancelRequested) {
        renderDateRangeDownloadButtonProgress(1);
        downloadBlob(blob, settings, snapshot);
      }
    } catch (error) {
      console.error("Unable to export Days Since ATH animation.", error);
      window.alert?.(error?.message || "Unable to export animation.");
    } finally {
      isDateRangeExporting = false;
      dateRangeExportCancelRequested = false;
      broadcastExportActive(false);
      resetDateRangeDownloadButton();
      updateDownloadEstimates();
      presentPendingDaysSpot();
      presentBlockHeight();
    }
  }

  function clearPlaybackScrubState() {
    dateRangeEndSliderScrubState.active = false;
    dateRangeEndSliderScrubState.pointerId = null;
    dateRangeEndSliderScrubState.resumeAfterRelease = false;
    dateRangeEndSliderScrubState.captureOnWrap = false;
  }

  function updatePlaybackActiveFlag() {
    const active = !!dateRangePlaybackState.hasSession;
    window.dateRangePlaybackActive = active;
    try {
      if (window.parent && window.parent !== window) {
        window.parent.dateRangePlaybackActive = active;
        window.parent.postMessage({ type: "wsb-days-since-ath-date-range-playback-active", active }, window.location.origin);
      }
    } catch (_) {
      // Ignore cross-frame access issues.
    }
  }

  function setRange(startIso, endIso, preset = "", options = {}) {
    if (!options.preservePlayback) stopPlayback({ restoreOriginalRange: false, renderAfter: false });
    state.startIso = clampIso(startIso);
    state.endIso = clampIso(endIso);
    state.currentIso = state.endIso;
    state.preset = inferPreset(state.startIso, state.endIso) || preset || "";
    render();
  }

  function applyPreset(preset) {
    const end = state.rows[state.rows.length - 1].date;
    setRange(getPresetStart(preset, end), end, preset);
  }

  function stepPlayback(timestampMs) {
    if (!state.playing || !dateRangePlaybackState.hasSession) {
      pause();
      return;
    }
    if (!dateRangePlaybackState.lastTimestampMs) dateRangePlaybackState.lastTimestampMs = timestampMs;
    const elapsedMs = Math.min(100, Math.max(0, timestampMs - dateRangePlaybackState.lastTimestampMs));
    dateRangePlaybackState.lastTimestampMs = timestampMs;
    dateRangePlaybackState.accumulatedMs += elapsedMs;
    const frameMs = 1000 / DEFAULT_RANGE_PLAYBACK_FPS;
    let currentEndIndex = findIndex(state.endIso, "floor");
    if (!Number.isFinite(currentEndIndex)) currentEndIndex = dateRangePlaybackState.currentEndIndex;
    let stepped = false;
    while (dateRangePlaybackState.accumulatedMs >= frameMs && currentEndIndex < dateRangePlaybackState.targetEndIndex) {
      currentEndIndex += Math.max(1, Math.round(state.speed));
      currentEndIndex = Math.min(currentEndIndex, dateRangePlaybackState.targetEndIndex);
      dateRangePlaybackState.accumulatedMs -= frameMs;
      stepped = true;
    }
    if (stepped) {
      dateRangePlaybackState.currentEndIndex = currentEndIndex;
      setRangeByIndices(dateRangePlaybackState.startIndex, currentEndIndex);
    }
    if (currentEndIndex >= dateRangePlaybackState.targetEndIndex) {
      stopPlayback({ restoreOriginalRange: true });
      return;
    }
    state.timer = window.requestAnimationFrame(stepPlayback);
  }

  function play() {
    if (state.playing) return;
    const { startIndex, endIndex } = getCurrentRangeIndices();
    if (!dateRangePlaybackState.hasSession) {
      dateRangePlaybackState = {
        hasSession: true,
        startIndex,
        targetEndIndex: endIndex,
        currentEndIndex: startIndex,
        originalStartIndex: startIndex,
        originalEndIndex: endIndex,
        lastTimestampMs: 0,
        accumulatedMs: 0,
      };
      updatePlaybackActiveFlag();
      setRangeByIndices(startIndex, startIndex);
    } else {
      const resumeEndIndex = Math.max(
        dateRangePlaybackState.startIndex,
        Math.min(dateRangePlaybackState.targetEndIndex, dateRangePlaybackState.currentEndIndex)
      );
      setRangeByIndices(dateRangePlaybackState.startIndex, resumeEndIndex);
    }
    state.playing = true;
    dateRangePlaybackState.lastTimestampMs = 0;
    dateRangePlaybackState.accumulatedMs = 0;
    state.timer = window.requestAnimationFrame(stepPlayback);
    render();
  }

  function pause() {
    if (!state.playing) return;
    window.cancelAnimationFrame(state.timer);
    state.timer = null;
    state.playing = false;
    dateRangePlaybackState.currentEndIndex = findIndex(state.endIso, "floor");
    render();
  }

  function stopPlayback(options = {}) {
    const restoreOriginalRange = !!options.restoreOriginalRange;
    const renderAfter = options.renderAfter !== false;
    const restoreStart = dateRangePlaybackState.originalStartIndex;
    const restoreEnd = dateRangePlaybackState.originalEndIndex;
    window.cancelAnimationFrame(state.timer);
    state.timer = null;
    state.playing = false;
    const hadSession = dateRangePlaybackState.hasSession;
    dateRangePlaybackState = {
      hasSession: false,
      startIndex: 0,
      targetEndIndex: 0,
      currentEndIndex: 0,
      originalStartIndex: 0,
      originalEndIndex: 0,
      lastTimestampMs: 0,
      accumulatedMs: 0,
    };
    updatePlaybackActiveFlag();
    clearPlaybackScrubState();
    if (restoreOriginalRange && hadSession && Number.isFinite(restoreStart) && Number.isFinite(restoreEnd)) {
      setRangeByIndices(restoreStart, restoreEnd);
      return;
    }
    state.currentIso = state.endIso;
    if (renderAfter) render();
  }

  function isKeyboardTextEntryActive() {
    const active = document.activeElement;
    if (!active) return false;
    const tag = String(active.tagName || "").toUpperCase();
    const type = String(active.type || "").toLowerCase();
    return (
      (tag === "INPUT" && type !== "range")
      || tag === "TEXTAREA"
      || tag === "SELECT"
      || active.isContentEditable
    );
  }

  function blurDateRangeKeyboardControlIfFocused() {
    const active = document.activeElement;
    if (
      active === el.startSlider
      || active === el.endSlider
      || active === el.playBtn
      || active === el.pauseBtn
      || active === el.stopBtn
      || active === el.speedBtn
      || (el.rangeButtons && el.rangeButtons.contains(active))
    ) {
      active.blur();
    }
  }

  function handleDateRangeSpaceShortcut() {
    if (!state.rows.length) {
      pendingSpacePlayback = true;
      return;
    }
    pendingSpacePlayback = false;
    if (state.playing) pause();
    else play();
  }

  function handleDateRangeArrowScrubbing(direction, detail = {}) {
    if (!dateRangePlaybackState.hasSession) return;
    const maxIdx = maxRangeIndex();
    const sessionStart = Math.max(0, Math.min(maxIdx, Math.round(dateRangePlaybackState.startIndex)));
    const sessionEnd = Math.max(sessionStart, Math.min(maxIdx, Math.round(dateRangePlaybackState.targetEndIndex)));
    let currentEnd = findIndex(state.endIso, "floor");
    if (!Number.isFinite(currentEnd)) currentEnd = dateRangePlaybackState.currentEndIndex || sessionStart;
    currentEnd = Math.max(sessionStart, Math.min(sessionEnd, Math.round(currentEnd)));
    const step = Math.max(1, Math.round(10 * DEFAULT_RANGE_PLAYBACK_FPS));
    const delta = detail.isStep ? direction : direction * step;
    const nextEnd = Math.max(sessionStart, Math.min(sessionEnd, currentEnd + delta));
    if (nextEnd === currentEnd) return;

    setRangeByIndices(sessionStart, nextEnd);
    dateRangePlaybackState.currentEndIndex = nextEnd;
    if (direction > 0 && state.playing && nextEnd === sessionEnd) pause();
  }

  function beginDateRangeEndSliderScrub(event) {
    if (!el.endSlider || !state.rows.length) return;
    if (typeof event.button === "number" && event.button !== 0) return;
    dateRangeEndSliderScrubState.active = true;
    dateRangeEndSliderScrubState.pointerId = Number.isFinite(event.pointerId) ? event.pointerId : null;
    dateRangeEndSliderScrubState.resumeAfterRelease = false;
    dateRangeEndSliderScrubState.captureOnWrap = false;
    if (state.playing) {
      pause();
      dateRangeEndSliderScrubState.resumeAfterRelease = true;
    }
    if (dateRangePlaybackState.hasSession) {
      dateRangePlaybackState.currentEndIndex = findIndex(state.endIso, "floor");
    }
    try {
      if (Number.isFinite(event.pointerId)) el.endSlider.setPointerCapture(event.pointerId);
    } catch (_) {}
  }

  function beginDateRangeStartSliderScrub(event) {
    if (!el.startSlider || !state.rows.length) return;
    if (typeof event.button === "number" && event.button !== 0) return;
    if (dateRangePlaybackState.hasSession) stopPlayback({ restoreOriginalRange: false });
  }

  function endDateRangeEndSliderScrub(event) {
    if (!dateRangeEndSliderScrubState.active) return;
    if (Number.isFinite(dateRangeEndSliderScrubState.pointerId)
      && Number.isFinite(event.pointerId)
      && event.pointerId !== dateRangeEndSliderScrubState.pointerId) {
      return;
    }
    try {
      if (dateRangeEndSliderScrubState.captureOnWrap && el.sliderWrap && Number.isFinite(event.pointerId)) {
        el.sliderWrap.releasePointerCapture(event.pointerId);
      } else if (el.endSlider && Number.isFinite(event.pointerId)) {
        el.endSlider.releasePointerCapture(event.pointerId);
      }
    } catch (_) {}

    const shouldResume = dateRangeEndSliderScrubState.resumeAfterRelease;
    clearPlaybackScrubState();
    dateRangeDragState = null;
    if (!dateRangePlaybackState.hasSession) return;

    const currentEndIndex = findIndex(state.endIso, "floor");
    dateRangePlaybackState.currentEndIndex = currentEndIndex;
    if (currentEndIndex < dateRangePlaybackState.startIndex || currentEndIndex >= dateRangePlaybackState.targetEndIndex) {
      stopPlayback({ restoreOriginalRange: false });
      return;
    }
    if (shouldResume) play();
  }

  function beginDateRangeSegmentDrag(event) {
    if (dateRangeEndSliderScrubState.active && !dateRangeEndSliderScrubState.captureOnWrap) return;
    if (!el.sliderWrap || !state.rows.length) return;
    if (typeof event.button === "number" && event.button !== 0) return;

    const { startIndex, endIndex, maxIndex } = getCurrentRangeIndices();
    const rect = el.sliderWrap.getBoundingClientRect();
    if (!Number.isFinite(rect.width) || rect.width <= 0) return;

    const pointerX = event.clientX;
    const startX = rect.left + (indexPercent(startIndex) / 100) * rect.width;
    const endX = rect.left + (indexPercent(endIndex) / 100) * rect.width;
    const handleGuardPx = 12;
    const nearStartHandle = Math.abs(pointerX - startX) <= handleGuardPx;
    const nearEndHandle = Math.abs(pointerX - endX) <= handleGuardPx;

    if (nearStartHandle || nearEndHandle) {
      const mode = nearStartHandle && nearEndHandle
        ? (Math.abs(pointerX - startX) <= Math.abs(pointerX - endX) ? "start" : "end")
        : (nearStartHandle ? "start" : "end");
      if (dateRangePlaybackState.hasSession && mode === "start") stopPlayback({ restoreOriginalRange: false });
      if (dateRangePlaybackState.hasSession && mode === "end") {
        dateRangeEndSliderScrubState.active = true;
        dateRangeEndSliderScrubState.pointerId = Number.isFinite(event.pointerId) ? event.pointerId : null;
        dateRangeEndSliderScrubState.resumeAfterRelease = !!state.playing;
        dateRangeEndSliderScrubState.captureOnWrap = true;
        if (state.playing) pause();
      }
      event.preventDefault();
      dateRangeDragState = {
        mode,
        pointerId: event.pointerId,
        startIndex,
        endIndex,
        maxIndex,
        startClientX: pointerX,
        wrapWidth: rect.width,
      };
      try {
        if (Number.isFinite(event.pointerId)) el.sliderWrap.setPointerCapture(event.pointerId);
      } catch (_) {}
      return;
    }

    if (dateRangePlaybackState.hasSession) {
      const clickedIndex = getDateRangeIndexFromPointerX(pointerX);
      if (!Number.isFinite(clickedIndex)) return;
      event.preventDefault();
      dateRangeEndSliderScrubState.active = true;
      dateRangeEndSliderScrubState.pointerId = Number.isFinite(event.pointerId) ? event.pointerId : null;
      dateRangeEndSliderScrubState.resumeAfterRelease = !!state.playing;
      dateRangeEndSliderScrubState.captureOnWrap = true;
      if (state.playing) pause();
      applyPlaybackEndScrubIndex(clickedIndex);
      try {
        if (Number.isFinite(event.pointerId)) el.sliderWrap.setPointerCapture(event.pointerId);
      } catch (_) {}
      return;
    }

    if (pointerX <= startX + handleGuardPx || pointerX >= endX - handleGuardPx) return;
    if (pointerX < startX || pointerX > endX || startIndex >= endIndex) return;
    event.preventDefault();
    dateRangeDragState = {
      mode: "range",
      pointerId: event.pointerId,
      startClientX: pointerX,
      startIndex,
      endIndex,
      maxIndex,
      wrapWidth: rect.width,
    };
    try {
      if (Number.isFinite(event.pointerId)) el.sliderWrap.setPointerCapture(event.pointerId);
    } catch (_) {}
  }

  function moveDateRangeSegmentDrag(event) {
    if (dateRangeEndSliderScrubState.active) {
      if (Number.isFinite(dateRangeEndSliderScrubState.pointerId)
        && Number.isFinite(event.pointerId)
        && event.pointerId !== dateRangeEndSliderScrubState.pointerId) {
        return;
      }
      event.preventDefault();
      const nextIndex = getDateRangeIndexFromPointerX(event.clientX);
      if (Number.isFinite(nextIndex)) applyPlaybackEndScrubIndex(nextIndex);
      return;
    }
    if (!dateRangeDragState || event.pointerId !== dateRangeDragState.pointerId) return;
    event.preventDefault();
    const pointerIndex = getDateRangeIndexFromPointerX(event.clientX);
    if (!Number.isFinite(pointerIndex)) return;

    if (dateRangeDragState.mode === "start" || dateRangeDragState.mode === "end") {
      const current = getCurrentRangeIndices();
      const nextStart = dateRangeDragState.mode === "start"
        ? Math.max(0, Math.min(current.endIndex, pointerIndex))
        : current.startIndex;
      const nextEnd = dateRangeDragState.mode === "end"
        ? Math.max(current.startIndex, Math.min(current.maxIndex, pointerIndex))
        : current.endIndex;
      setRangeByIndices(nextStart, nextEnd);
      return;
    }

    const deltaPx = event.clientX - dateRangeDragState.startClientX;
    const deltaIndex = Math.round((deltaPx / Math.max(1, dateRangeDragState.wrapWidth)) * Math.max(1, dateRangeDragState.maxIndex));
    const nextRange = dateRangeController?.moveRangeByDelta(dateRangeDragState.startIndex, dateRangeDragState.endIndex, deltaIndex);
    if (nextRange) setRangeByIndices(nextRange.startIndex, nextRange.endIndex);
  }

  function endDateRangeSegmentDrag(event) {
    if (dateRangeEndSliderScrubState.active) {
      endDateRangeEndSliderScrub(event);
      return;
    }
    if (!dateRangeDragState || event.pointerId !== dateRangeDragState.pointerId) return;
    try {
      if (Number.isFinite(event.pointerId)) el.sliderWrap?.releasePointerCapture(event.pointerId);
    } catch (_) {}
    dateRangeDragState = null;
  }

  function bindEvents() {
    const startPicker = makeDatePicker({
      align: "left",
      anchorEl: el.startBtn,
      getSelected: () => el.startInput.value,
      getMin: () => el.startInput.min || state.rows[0]?.date || "",
      getMax: () => el.startInput.max || state.endIso || "",
      isDisabled: () => false,
      onSelect: (isoVal) => {
        stopPlayback({ restoreOriginalRange: false });
        setRange(isoVal, state.endIso, "");
        endPicker.rebuildCalendar();
      },
    });
    const endPicker = makeDatePicker({
      align: "left",
      anchorEl: el.endBtn,
      getSelected: () => el.endInput.value,
      getMin: () => el.endInput.min || state.startIso || "",
      getMax: () => el.endInput.max || state.rows[state.rows.length - 1]?.date || "",
      isDisabled: () => false,
      onSelect: (isoVal) => {
        stopPlayback({ restoreOriginalRange: false });
        setRange(state.startIso, isoVal, "");
        startPicker.rebuildCalendar();
      },
    });
    el.startBtn.addEventListener("click", startPicker.toggle);
    el.endBtn.addEventListener("click", endPicker.toggle);
    el.startInput.addEventListener("change", () => setRange(el.startInput.value, state.endIso, ""));
    el.endInput.addEventListener("change", () => setRange(state.startIso, el.endInput.value, ""));
    el.rangeButtons.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-range-preset]");
      if (btn) applyPreset(btn.dataset.rangePreset);
    });
    el.rangeDaysInput.addEventListener("change", () => {
      const days = Number.parseInt(el.rangeDaysInput.value.replace(/[^\d]/g, ""), 10);
      if (!Number.isFinite(days) || days < 1) return;
      setRange(addDays(state.endIso, -days + 1), state.endIso, "");
    });
    el.startSlider?.addEventListener("input", () => {
      const currentEnd = findIndex(state.endIso, "floor");
      const startIdx = Math.max(0, Math.min(Number(el.startSlider.value) || 0, currentEnd));
      setRangeByIndices(startIdx, currentEnd);
    });
    el.startSlider?.addEventListener("pointerdown", beginDateRangeStartSliderScrub);
    el.endSlider?.addEventListener("input", () => {
      const currentStart = dateRangePlaybackState.hasSession
        ? dateRangePlaybackState.startIndex
        : findIndex(state.startIso, "ceil");
      const endIdx = Math.max(currentStart, Number(el.endSlider.value) || currentStart);
      setRangeByIndices(currentStart, endIdx);
      if (dateRangePlaybackState.hasSession) dateRangePlaybackState.currentEndIndex = endIdx;
    });
    el.endSlider?.addEventListener("pointerdown", beginDateRangeEndSliderScrub);
    el.endSlider?.addEventListener("pointerup", endDateRangeEndSliderScrub);
    el.endSlider?.addEventListener("pointercancel", endDateRangeEndSliderScrub);
    el.sliderWrap?.addEventListener("pointerdown", beginDateRangeSegmentDrag);
    el.sliderWrap?.addEventListener("pointermove", moveDateRangeSegmentDrag);
    el.sliderWrap?.addEventListener("pointerup", endDateRangeSegmentDrag);
    el.sliderWrap?.addEventListener("pointercancel", endDateRangeSegmentDrag);
    window.WSBDashboardComponents.bindPlaybackKeyboardShortcuts({
      blurControls: blurDateRangeKeyboardControlIfFocused,
      isTextEntry: (active, event) => isKeyboardTextEntryActive()
        || ((event?.code === "Space" || event?.key === " " || event?.key === "Spacebar") && active?.matches?.("[data-price-scale], [data-days-scale]")),
      onSpace: handleDateRangeSpaceShortcut,
      isPlaybackActive: () => dateRangePlaybackState.hasSession,
      onArrow: (direction, _event, detail) => handleDateRangeArrowScrubbing(direction, detail),
      isEscapeActive: () => dateRangePlaybackState.hasSession,
      onEscape: () => stopPlayback({ restoreOriginalRange: true }),
    });
    el.playBtn.addEventListener("click", play);
    el.pauseBtn.addEventListener("click", pause);
    el.stopBtn.addEventListener("click", () => stopPlayback({ restoreOriginalRange: true }));
    el.speedBtn.addEventListener("click", () => {
      const idx = SPEEDS.indexOf(state.speed);
      state.speed = SPEEDS[(idx + 1) % SPEEDS.length] || 1;
      render();
    });
    el.chartModeButtons?.addEventListener("click", (event) => {
      const button = event.target instanceof Element ? event.target.closest("[data-chart-mode]") : null;
      const nextMode = window.WSBDashboardComponents.toggleTwoPanelMode({
        group: el.chartModeButtons,
        currentMode: state.chartMode,
        leftValue: "price",
        rightValue: "days",
        activeClass: "is-selected",
        buttonSelector: "[data-chart-mode]",
      }, button);
      if (!isChartMode(nextMode) || nextMode === state.chartMode) return;
      state.chartMode = nextMode;
      render();
    });
    el.priceScaleButtons?.addEventListener("click", (event) => {
      const button = event.target instanceof Element ? event.target.closest("[data-price-scale]") : null;
      if (!button || button.disabled || isDateRangeExporting) return;
      const scaleMode = state.priceScaleMode === "log" ? "linear" : "log";
      scaleTransitions.start("price", state.priceScaleMode, scaleMode);
      state.priceScaleMode = scaleMode;
      render();
    });
    el.daysScaleButtons?.addEventListener("click", (event) => {
      const button = event.target instanceof Element ? event.target.closest("[data-days-scale]") : null;
      if (!button || button.disabled || isDateRangeExporting) return;
      const scaleMode = state.daysScaleMode === "log" ? "linear" : "log";
      scaleTransitions.start("days", state.daysScaleMode, scaleMode);
      state.daysScaleMode = scaleMode;
      render();
    });
    el.expandBtn?.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleExpandedLayout();
    });
    document.getElementById("downloadImageBtn")?.addEventListener("click", downloadImage);
    el.downloadBtn?.addEventListener("click", downloadDateRangeAnimation);
    el.settingsDownloadBtn?.addEventListener("click", () => {
      if (!isDateRangeExporting) setSettingsMenuOpen(false);
      downloadDateRangeAnimation();
    });
    el.settingsBtn?.addEventListener("click", (event) => {
      event.stopPropagation();
      setSettingsMenuOpen(!el.settingsMenu?.classList.contains("open"));
    });
    el.settingsMenu?.addEventListener("click", (event) => {
      const button = event.target instanceof Element ? event.target.closest(".download-setting-option[data-value]") : null;
      if (!button) return;
      if (button.closest("#downloadChartModeSelect")) {
        window.WSBDashboardComponents.toggleRequiredButtonGroupItem(el.downloadChartModeSelect, button);
      } else {
        setDownloadSettingGroupValue(button.closest(".download-setting-button-row"), button.dataset.value);
      }
      persistDownloadSettingsFromControls();
    });
    el.settingsMenu?.addEventListener("change", (event) => {
      if (event.target === el.downloadEndFrameHoldToggle) persistDownloadSettingsFromControls();
    });
    document.addEventListener("click", (event) => {
      if (!el.settingsMenu?.classList.contains("open")) return;
      if (el.settingsMenu.contains(event.target) || el.settingsBtn?.contains(event.target)) return;
      setSettingsMenuOpen(false);
    });
    el.athLabelsToggle?.addEventListener("change", () => {
      state.showAthLabels = el.athLabelsToggle.checked;
      render();
    });
    el.athMarkersToggle?.addEventListener("change", () => {
      state.showAthMarkers = el.athMarkersToggle.checked;
      render();
    });
    el.halvingsToggle?.addEventListener("change", () => {
      state.showHalvings = el.halvingsToggle.checked;
      render();
    });
    window.WSBDashboardComponents.bindDashboardActions({
      copyButton: el.copyLink,
      resetButton: el.reset,
      getShareUrl: () => DASHBOARD_COMPONENTS.buildShareUrl({ slug: "days_since_ath", state: captureShareState() }),
      copyDefaultIcon: ICONS.copyLink,
      copyCopiedIcon: ICONS.copyCopied,
      setCopyIcon: (icon) => setButtonIcon("copyDashboardIcon", icon),
      onReset: () => {
        scaleTransitions.finish();
        localStorage.removeItem(STORAGE_KEY);
        state.preset = "full";
        state.speed = 1;
        state.chartMode = "both";
        state.priceScaleMode = "log";
        state.daysScaleMode = "linear";
        state.showAthLabels = true;
        state.showAthMarkers = true;
        state.showHalvings = true;
        applyPreset("full");
      },
    });
    window.addEventListener("resize", render);
    window.addEventListener("resize", constrainDownloadSettingsMenuToViewport);
  }

  async function fetchDaysText(fetchResource, url) {
    const response = await fetchResource(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`Failed to load ${url} (${response.status})`);
    return response.text();
  }

  async function sha256Text(text) {
    if (!window.crypto?.subtle || typeof TextEncoder !== "function") return "";
    const bytes = new TextEncoder().encode(text);
    const digest = await window.crypto.subtle.digest("SHA-256", bytes);
    return Array.from(new Uint8Array(digest), (value) => value.toString(16).padStart(2, "0")).join("");
  }

  function buildDaysRows(csvText) {
    const rawRows = parseCsv(csvText);
    const rows = rawRows.map((row) => {
      const date = isoFromRow(row);
      const rawPrice = Number(row.daily_high || row.price);
      const snapshotPrice = Number(row.price);
      const rawHeight = Number(row.block_height);
      return {
        date,
        timestamp: row.timestamp || row.date || "",
        price: Math.max(Number.isFinite(rawPrice) ? rawPrice : 0, PRICE_FALLBACK),
        snapshotPrice: Number.isFinite(snapshotPrice) ? snapshotPrice : rawPrice,
        height: Number.isFinite(rawHeight) ? rawHeight : NaN,
        sourcePrice: rawPrice,
      };
    });
    let athPrice = PRICE_FALLBACK;
    let athDate = rows[0]?.date || "";
    rows.forEach((row) => {
      row.isAth = !isNotValued(row.price) && row.price > athPrice;
      if (row.price >= athPrice) {
        athPrice = row.price;
        athDate = row.date;
      }
      row.athPrice = athPrice;
      row.athDate = athDate;
      row.daysSinceAth = dayDiff(athDate, row.date);
    });
    return rows;
  }

  async function prepareDaysCandidate(fetchResource, expectedMarkerSignature = "") {
    const markerSignature = String(expectedMarkerSignature || "").trim()
      || (await fetchDaysText(fetchResource, PUBLICATION_URL)).trim();
    const marker = JSON.parse(markerSignature);
    const csvText = await fetchDaysText(fetchResource, DATA_URL);
    const dataHash = await sha256Text(csvText);
    return {
      marker,
      markerSignature,
      rows: buildDaysRows(csvText),
      dataHash,
      dataSignature: dataHash,
    };
  }

  function validateDaysCandidate(candidate, { allowRegression = false } = {}) {
    const marker = candidate?.marker;
    const nextRows = candidate?.rows;
    const artifact = marker?.artifact;
    const expectedHash = String(artifact?.sha256 || "").toLowerCase();
    if (!marker || Number(marker.schema_version) !== 1) return false;
    if (String(artifact?.path || "") !== "assets/daily_price.csv") return false;
    if (!/^[a-f0-9]{64}$/.test(expectedHash) || candidate?.dataHash !== expectedHash) return false;
    if (!Array.isArray(nextRows) || nextRows.length < 6000) return false;
    if (nextRows.length !== Number(artifact.rows)) return false;
    if (nextRows[0]?.date !== String(marker.first_date || "")) return false;
    if (nextRows[nextRows.length - 1]?.date !== String(marker.latest_date || "")) return false;
    if (String(nextRows[nextRows.length - 1]?.timestamp || "") !== String(marker.latest_timestamp || "")) return false;
    if (Number(nextRows[nextRows.length - 1]?.height) !== Number(marker.latest_block_height)) return false;
    if (nextRows[0]?.date !== "2009-01-03") return false;

    let previousDate = "";
    let previousHeight = -1;
    for (const row of nextRows) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(String(row?.date || ""))) return false;
      if (!String(row.timestamp || "").startsWith(row.date)) return false;
      if (!Number.isFinite(row.sourcePrice) || row.sourcePrice < 0) return false;
      if (!Number.isInteger(row.height) || row.height < previousHeight) return false;
      if (previousDate && dayDiff(previousDate, row.date) !== 1) return false;
      if (!Number.isFinite(row.athPrice) || !Number.isInteger(row.daysSinceAth) || row.daysSinceAth < 0) return false;
      previousDate = row.date;
      previousHeight = row.height;
    }

    if (!allowRegression && state.rows.length) {
      const currentLatest = state.rows[state.rows.length - 1];
      const nextLatest = nextRows[nextRows.length - 1];
      if (nextRows.length < state.rows.length) return false;
      if (nextLatest.date < currentLatest.date) return false;
      if (nextLatest.height < currentLatest.height) return false;
    }
    return true;
  }

  async function loadInitialDaysCandidate() {
    let lastError = null;
    for (let attempt = 0; attempt < 4; attempt += 1) {
      try {
        const fetchResource = (url, init) => fetch(url, { ...(init || {}), cache: "no-store" });
        const before = (await fetchDaysText(fetchResource, PUBLICATION_URL)).trim();
        const candidate = await prepareDaysCandidate(fetchResource, before);
        const after = (await fetchDaysText(fetchResource, PUBLICATION_URL)).trim();
        if (before !== after) throw new Error("Days Since ATH data changed during initial loading.");
        if (!validateDaysCandidate(candidate, { allowRegression: true })) {
          throw new Error("Days Since ATH publication is incomplete or inconsistent.");
        }
        return candidate;
      } catch (error) {
        lastError = error;
        if (attempt < 3) await new Promise((resolve) => window.setTimeout(resolve, 150 * (attempt + 1)));
      }
    }
    throw lastError || new Error("Could not load a complete Days Since ATH generation.");
  }

  function rowDateAt(rows, index, fallback = "") {
    return rows[Math.max(0, Math.min(rows.length - 1, Number(index) || 0))]?.date || fallback;
  }

  function restorePlaybackIndices(oldRows, oldMax) {
    if (!dateRangePlaybackState.hasSession || !oldRows.length) return;
    const newMax = maxRangeIndex();
    const startDate = rowDateAt(oldRows, dateRangePlaybackState.startIndex, state.startIso);
    const targetDate = rowDateAt(oldRows, dateRangePlaybackState.targetEndIndex, state.endIso);
    const currentDate = rowDateAt(oldRows, dateRangePlaybackState.currentEndIndex, state.endIso);
    const originalStartDate = rowDateAt(oldRows, dateRangePlaybackState.originalStartIndex, state.startIso);
    const originalEndDate = rowDateAt(oldRows, dateRangePlaybackState.originalEndIndex, state.endIso);
    const targetTrackedLatest = dateRangePlaybackState.targetEndIndex >= oldMax;
    const originalEndTrackedLatest = dateRangePlaybackState.originalEndIndex >= oldMax;
    dateRangePlaybackState.startIndex = Math.max(0, findIndex(startDate, "nearest"));
    dateRangePlaybackState.targetEndIndex = targetTrackedLatest
      ? newMax
      : Math.max(dateRangePlaybackState.startIndex, findIndex(targetDate, "nearest"));
    dateRangePlaybackState.currentEndIndex = Math.max(
      dateRangePlaybackState.startIndex,
      Math.min(dateRangePlaybackState.targetEndIndex, findIndex(currentDate, "nearest")),
    );
    dateRangePlaybackState.originalStartIndex = Math.max(0, findIndex(originalStartDate, "nearest"));
    dateRangePlaybackState.originalEndIndex = originalEndTrackedLatest
      ? newMax
      : Math.max(dateRangePlaybackState.originalStartIndex, findIndex(originalEndDate, "nearest"));
  }

  function installDaysCandidate(candidate, { preserveSelection = true } = {}) {
    const rowsChanged = !daysInitializationComplete || candidate.dataSignature !== daysInstalledDataSignature;
    daysInstalledPublicationSignature = candidate.markerSignature;
    if (!rowsChanged) return false;

    const oldRows = state.rows;
    const oldMax = Math.max(0, oldRows.length - 1);
    const oldLatestDate = oldRows[oldMax]?.date || "";
    const oldStartIso = state.startIso;
    const oldEndIso = state.endIso;
    const oldCurrentIso = state.currentIso;
    const endTrackedLatest = !!oldLatestDate && oldEndIso === oldLatestDate;
    const currentTrackedEnd = oldCurrentIso === oldEndIso;

    state.rows = candidate.rows;
    daysInstalledDataSignature = candidate.dataSignature;
    if (!preserveSelection || !oldRows.length) {
      state.startIso = state.rows[0]?.date || "";
      state.endIso = state.rows[state.rows.length - 1]?.date || "";
      state.currentIso = state.endIso;
      return true;
    }

    state.startIso = clampIso(oldStartIso);
    state.endIso = endTrackedLatest ? state.rows[state.rows.length - 1].date : clampIso(oldEndIso);
    if (state.preset && state.preset !== "custom" && endTrackedLatest) {
      state.startIso = getPresetStart(state.preset, state.endIso);
    }
    state.currentIso = currentTrackedEnd ? state.endIso : clampIso(oldCurrentIso);
    normalizeState();
    restorePlaybackIndices(oldRows, oldMax);
    return true;
  }

  function isDaysRefreshEditActive() {
    const active = document.activeElement;
    if (!active) return false;
    if (active.isContentEditable) return true;
    const tag = String(active.tagName || "").toUpperCase();
    if (tag === "TEXTAREA") return true;
    if (tag !== "INPUT") return false;
    return [
      "date",
      "datetime-local",
      "email",
      "month",
      "number",
      "password",
      "search",
      "tel",
      "text",
      "time",
      "url",
      "week",
    ].includes(String(active.type || "text").toLowerCase());
  }

  function daysPresentationBlocked() {
    return document.visibilityState !== "visible"
      || isDaysRefreshEditActive()
      || !!dateRangeDragState
      || !!dateRangeEndSliderScrubState.active;
  }

  function presentPendingDaysSpot() {
    if (!daysSpotPresentationPending || !daysInitializationComplete || daysPresentationBlocked()
        || daysRefreshPresentationPending || isDateRangeExporting || state.playing
        || dateRangePlaybackState.hasSession) return;
    daysSpotPresentationPending = false;
    render();
  }

  function presentBlockHeight() {
    // The interactive axes are dates. A block alone changes only the chip.
    cachedLiveRows = null;
    if (daysInitializationComplete && liveViewAllowed() && document.visibilityState === "visible") {
      updateLivePriceChips();
    }
  }

  function registerDaysFeeds() {
    blocks = window.WSBBitcoinChainTip.createWithPublication({ onChange: presentBlockHeight });
    spotFeed = window.WSBBitcoinSpotPrice?.create({
      onQuote: (quote) => {
        observedSpotHigh = ATH_LIVE?.observeHigh(observedSpotHigh, quote) || observedSpotHigh;
        updateLivePriceChips();
        quote = selectedDaysSpotQuote();
        const nextPrice = quote?.price || null;
        const nextDay = quote ? new Date(quote.at).toISOString().slice(0, 10) : "";
        if (nextPrice !== lastSpotPrice || nextDay !== lastSpotDay) {
          lastSpotPrice = nextPrice;
          lastSpotDay = nextDay;
          daysSpotPresentationPending = true;
          presentPendingDaysSpot();
        }
      },
    });
    window.WSBLiveSnapshot.start(ATH_LIVE.fetchHigh, candle => {
      observedSpotHigh = ATH_LIVE.observeHigh(observedSpotHigh, candle);
      cachedLiveRows = null;
      daysSpotPresentationPending = true;
      presentPendingDaysSpot();
    });
    blocks.start();
    spotFeed?.start();
    document.addEventListener("visibilitychange", presentPendingDaysSpot);
    document.addEventListener("visibilitychange", presentBlockHeight);
    document.addEventListener("focusout", () => window.setTimeout(presentPendingDaysSpot, 0));
    window.addEventListener("pointerup", () => window.setTimeout(presentPendingDaysSpot, 0));
    window.addEventListener("pagehide", () => { blocks.stop(); spotFeed?.stop(); });
    window.addEventListener("pageshow", () => { blocks.start(); spotFeed?.start(); });
  }

  function presentPendingDaysRefresh() {
    if (!daysRefreshPresentationPending || !daysInitializationComplete || daysPresentationBlocked()) return;
    daysRefreshPresentationPending = false;
    daysSpotPresentationPending = false;
    render();
  }

  function scheduleDaysRefreshPresentationRetry() {
    if (!daysRefreshPresentationPending
        || document.visibilityState !== "visible"
        || daysRefreshPresentationRetryTimer
        || daysRefreshPresentationRetryAttempts >= 20) return;
    daysRefreshPresentationRetryAttempts += 1;
    daysRefreshPresentationRetryTimer = window.setTimeout(() => {
      daysRefreshPresentationRetryTimer = 0;
      presentPendingDaysRefresh();
      scheduleDaysRefreshPresentationRetry();
    }, 150);
  }

  function queueDaysRefreshPresentation() {
    daysRefreshPresentationPending = true;
    daysRefreshPresentationRetryAttempts = 0;
    presentPendingDaysRefresh();
    // Embedded modal focus can occasionally return to <body> without a
    // focusout event. A short, bounded fallback prevents that transition from
    // stranding a ready presentation; normal focusout remains the fast path.
    scheduleDaysRefreshPresentationRetry();
  }

  function finishDaysInitialization() {
    if (daysInitializationComplete) {
      queueDaysRefreshPresentation();
      return;
    }
    const saved = readState();
    loadDownloadSettings();
    const restoredPlayback = restorePausedPlaybackSession(saved);
    const hasSharedRange = DASHBOARD_COMPONENTS.readShareState() && saved.startIso && saved.endIso;
    if (!restoredPlayback && !hasSharedRange && state.preset && state.preset !== "custom") {
      state.endIso = state.rows[state.rows.length - 1].date;
      state.startIso = getPresetStart(state.preset, state.endIso);
      state.currentIso = state.endIso;
    }
    render();
    daysInitializationComplete = true;
    daysRefreshPresentationPending = false;
    daysSpotPresentationPending = false;
    chartLoaders?.hide?.();
    if (pendingSpacePlayback) {
      pendingSpacePlayback = false;
      requestAnimationFrame(() => handleDateRangeSpaceShortcut());
    }
  }

  function registerDaysRefreshAdapter() {
    if (daysRefreshAdapterRegistered) return;
    const controller = window.WSBWebappDataAutoRefresh;
    if (!controller || typeof controller.register !== "function") return;
    daysRefreshAdapterRegistered = true;
    controller.register({
      getInstalledSignature: () => daysInstalledPublicationSignature,
      prepare: (context) => prepareDaysCandidate(context.fetchFresh, context.signature),
      validate: (candidate) => validateDaysCandidate(candidate),
      commit: (candidate) => {
        if (isDateRangeExporting || state.playing || dateRangeDragState || dateRangeEndSliderScrubState.active) return false;
        const wasInitialized = daysInitializationComplete;
        const rowsChanged = installDaysCandidate(candidate, { preserveSelection: wasInitialized });
        if (!wasInitialized) {
          finishDaysInitialization();
          return true;
        }
        if (rowsChanged) {
          queueDaysRefreshPresentation();
        }
        return true;
      },
      onError: (error) => {
        console.warn("Days Since ATH background refresh failed; keeping the current data visible.", error);
      },
    });
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") presentPendingDaysRefresh();
    });
    document.addEventListener("focusout", () => window.setTimeout(presentPendingDaysRefresh, 0));
    window.addEventListener("pointerup", () => window.setTimeout(presentPendingDaysRefresh, 0));
    window.addEventListener("pointercancel", () => window.setTimeout(presentPendingDaysRefresh, 0));
  }

  async function init() {
    bindEvents();
    registerDaysFeeds();
    try {
      const candidate = await loadInitialDaysCandidate();
      installDaysCandidate(candidate, { preserveSelection: false });
      finishDaysInitialization();
    } finally {
      registerDaysRefreshAdapter();
    }
  }

  init().catch((error) => {
    chartLoaders?.hide?.();
    console.error("Unable to load Days Since ATH dashboard.", error);
    if (updatedTimeZoneChip) updatedTimeZoneChip.setText("Load failed");
    else el.updatedKpi.textContent = "Load failed";
  });
}());
