(() => {
  const CURRENT_SERIES = document.body.dataset.dashboardSlug === "bitcoin_quantum_exposure";
  const SLUG = CURRENT_SERIES ? "bitcoin_quantum_exposure" : "quantum_exposure";
  const STANDALONE_FILENAME = SLUG + ".png";
  const IMAGE_LIST_URL = "assets/image_list.json";
  const DASHBOARD_URL = CURRENT_SERIES
    ? "webapps/quantum_exposure_v3/dashboard.html"
    : "webapps/quantum_exposure/dashboard.html";
  const FAVORITES_STORAGE_KEY = "favorites";
  const MODAL_NAV_SNAPSHOT_KEY = "wsb_modal_nav_snapshot_v2";
  const MODAL_NAV_SNAPSHOT_VERSION = 3;
  const DASHBOARD_GRID_ORDER_KEY = "wsb_dashboard_grid_order_v1";
  const GRID_FOCUS_RESTORE_KEY = "wsb_pending_grid_focus_filename_v1";
  const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);
  const IS_LOCAL_HOST = LOCAL_HOSTS.has(String(location.hostname || "").toLowerCase());

  const modal = document.getElementById("modal");
  const modalImg = document.getElementById("modal-img");
  const modalEmbedWrap = document.getElementById("modal-embed-wrap");
  const modalEmbed = document.getElementById("modal-embed");
  const modalFavBtn = document.getElementById("modal-fav-btn");
  const xLink = document.getElementById("x-link");
  const nostrLink = document.getElementById("nostr-link");
  const youtubeLink = document.getElementById("youtube-link");
  const youtubeOverlay = document.getElementById("youtube-overlay");
  const youtubeOverlayClose = document.getElementById("youtubeOverlayClose");
  const youtubeIframe = document.getElementById("youtube-iframe");

  let currentImage = {
    filename: STANDALONE_FILENAME,
    title: "Bitcoin Quantum Exposure",
    description: "",
    latest_x: "",
    latest_nostr: "",
    latest_youtube: "",
  };
  let currentIndex = 0;
  let imageListCache = null;
  let imageListPromise = null;
  let currentYoutubeUrl = "";
  let snapshotReportControlsAnchor = null;
  let snapshotReportControlsOriginalParent = null;
  let snapshotReportControlsUnderlay = null;

  function getModalControls() {
    const controls = document.querySelector(".modal-controls");
    return controls instanceof HTMLElement ? controls : null;
  }

  function ensureSnapshotReportControlsUnderlay() {
    if (snapshotReportControlsUnderlay instanceof HTMLElement && snapshotReportControlsUnderlay.isConnected) {
      return snapshotReportControlsUnderlay;
    }
    if (!(modal instanceof HTMLElement)) return null;

    const underlay = document.createElement("div");
    underlay.className = "modal-controls-underlay";
    underlay.hidden = true;
    underlay.setAttribute("aria-hidden", "true");
    modal.appendChild(underlay);
    snapshotReportControlsUnderlay = underlay;
    return underlay;
  }

  function parkSnapshotReportControls() {
    const controls = getModalControls();
    const underlay = ensureSnapshotReportControlsUnderlay();
    if (!controls || !underlay || controls.parentElement === underlay) return;

    snapshotReportControlsOriginalParent = controls.parentNode;
    snapshotReportControlsAnchor = document.createComment("snapshot-report-controls-anchor");
    snapshotReportControlsOriginalParent?.insertBefore(snapshotReportControlsAnchor, controls);
    underlay.hidden = false;
    underlay.appendChild(controls);
  }

  function restoreSnapshotReportControls() {
    const controls = getModalControls();
    const underlay = snapshotReportControlsUnderlay;
    if (!controls || !(underlay instanceof HTMLElement) || controls.parentElement !== underlay) return;

    const targetParent = snapshotReportControlsAnchor?.parentNode || snapshotReportControlsOriginalParent;
    if (targetParent instanceof Node) {
      if (snapshotReportControlsAnchor?.parentNode === targetParent) {
        targetParent.insertBefore(controls, snapshotReportControlsAnchor);
      } else {
        targetParent.appendChild(controls);
      }
    }

    snapshotReportControlsAnchor?.remove();
    snapshotReportControlsAnchor = null;
    snapshotReportControlsOriginalParent = null;
    underlay.hidden = true;
  }

  function setSnapshotReportShellState(isOpen) {
    const active = !!isOpen;
    document.body?.classList?.toggle("snapshot-report-shell-open", active);

    const modalControls = getModalControls();
    if (modalControls instanceof HTMLElement) {
      modalControls.setAttribute("aria-hidden", active ? "true" : "false");
      modalControls.toggleAttribute("inert", active);
    }

    if (
      active
      && document.activeElement instanceof HTMLElement
      && modalControls instanceof HTMLElement
      && modalControls.contains(document.activeElement)
    ) {
      document.activeElement.blur();
    }

    if (active) {
      parkSnapshotReportControls();
    } else {
      restoreSnapshotReportControls();
    }
  }

  function applyStandaloneFocusOrder() {
    if (!document.body || document.body.getAttribute("data-standalone-modal-shell") !== "1") return;

    const modalControls = getModalControls();
    const orderedFocusables = [];

    if (modalControls) {
      const controls = Array.from(modalControls.querySelectorAll("button.close-btn, a.close-btn"));
      controls.forEach((el) => {
        if (!(el instanceof HTMLElement)) return;
        const isDisabledLink = el.getAttribute("aria-disabled") === "true" || el.getAttribute("tabindex") === "-1";
        if (isDisabledLink) return;
        orderedFocusables.push(el);
      });
    }

    const buyCoffeeButton = document.getElementById("buyCoffeeBtn");
    const shellThemeButton = document.getElementById("shellThemeToggle");
    if (buyCoffeeButton instanceof HTMLElement) orderedFocusables.push(buyCoffeeButton);
    if (shellThemeButton instanceof HTMLElement) orderedFocusables.push(shellThemeButton);

    orderedFocusables.forEach((el, idx) => {
      el.setAttribute("tabindex", String(idx + 1));
    });
  }

  function getPageBasePath() {
    const parts = window.location.pathname.replace(/^\/+|\/+$/g, "").split("/").filter(Boolean);
    if (parts.length <= 1) return "";
    return `/${parts.slice(0, -1).join("/")}`;
  }

  function normalizeJoinedPath(value) {
    return String(value || "").replace(/\/{2,}/g, "/");
  }

  function getStandalonePath() {
    const base = getPageBasePath();
    const path = IS_LOCAL_HOST
      ? `${base}/${SLUG}.html`
      : `${base}/${SLUG}`;
    return normalizeJoinedPath(path);
  }

  function getHomeUrl() {
    return normalizeJoinedPath(`${getPageBasePath() || ""}/`);
  }

  function slugFromFilename(filename) {
    return String(filename || "").replace(/\.png$/i, "");
  }

  function getMainRouteUrl(filename) {
    const slug = slugFromFilename(filename);
    const localStandaloneBySlug = {
      bitcoin_quantum_exposure: 'bitcoin_quantum_exposure.html',
      quantum_exposure: 'quantum_exposure.html',
      bip110_signaling: 'bip110_signaling.html',
      dca_cost_basis: 'dca_cost_basis.html',
      days_since_ath: 'days_since_ath.html',
      moving_average: 'moving_average.html',
      eoe_growth: 'eoe_growth.html',
      dca_comparison: 'dca_comparison.html',
      patoshi_pattern: 'patoshi_pattern.html',
      node_count: 'node_count.html',
      bitcoin_dominance: 'bitcoin_dominance.html',
      bitcoin_net_worth: 'bitcoin_net_worth.html',
            issuance_rate: 'issuance_rate.html',
            mined_supply_price: 'mined_supply_price.html',
            price_distribution: 'price_distribution.html',
      target_and_block_hashes: 'target_and_block_hashes.html',
      casascius_explorer: 'casascius_explorer.html',
      uoa: 'uoa.html',
    };

    if (slug === SLUG) return getStandalonePath();

    const base = getPageBasePath();
    if (IS_LOCAL_HOST) {
      const localStandalone = localStandaloneBySlug[slug];
      if (localStandalone) {
        return normalizeJoinedPath(`${base}/${localStandalone}`);
      }
      return normalizeJoinedPath(`${getPageBasePath()}/view.html#${encodeURIComponent(slug)}`);
    }
    return normalizeJoinedPath(`${base}/${slug}`);
  }

  function imgSrc(filename) {
    return normalizeJoinedPath(`${getPageBasePath()}/assets/${filename}`);
  }

  function readFavorites() {
    try {
      const raw = localStorage.getItem(FAVORITES_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed : [];
    } catch (_) {
      return [];
    }
  }

  function writeFavorites(favorites) {
    localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify(favorites));
  }

  function readDashboardGridOrder() {
    try {
      const parsed = JSON.parse(localStorage.getItem(DASHBOARD_GRID_ORDER_KEY) || "[]");
      return normalizeModalNavigationSnapshot(Array.isArray(parsed) ? parsed : []);
    } catch (_) {
      return [];
    }
  }

  function applyStoredDashboardGridOrder(list) {
    if (!Array.isArray(list) || !list.length) return [];
    const storedOrder = readDashboardGridOrder();
    if (!storedOrder.length) return list.slice();
    const orderIndex = new Map(storedOrder.map((filename, index) => [filename, index]));
    if (!orderIndex.has('bitcoin_quantum_exposure.png')) orderIndex.set('bitcoin_quantum_exposure.png', -1);
    return list
      .map((item, index) => ({ item, index }))
      .sort((a, b) => {
        const aOrder = orderIndex.has(a.item.filename) ? orderIndex.get(a.item.filename) : Number.POSITIVE_INFINITY;
        const bOrder = orderIndex.has(b.item.filename) ? orderIndex.get(b.item.filename) : Number.POSITIVE_INFINITY;
        if (aOrder !== bOrder) return aOrder - bOrder;
        return a.index - b.index;
      })
      .map(({ item }) => item);
  }

  function isFavorite(filename) {
    return readFavorites().includes(filename);
  }

  function updateFavoriteButton() {
    if (!modalFavBtn) return;
    const active = isFavorite(currentImage.filename);
    modalFavBtn.textContent = active ? "★" : "☆";
    modalFavBtn.classList.toggle("filled", active);
  }

  function setLinkState(anchor, href) {
    if (!anchor) return;
    if (href) {
      anchor.href = href;
      anchor.classList.remove("disabled");
      anchor.removeAttribute("aria-disabled");
      anchor.removeAttribute("tabindex");
      return;
    }
    anchor.href = "#";
    anchor.classList.add("disabled");
    anchor.setAttribute("aria-disabled", "true");
    anchor.setAttribute("tabindex", "-1");
  }

  function extractYoutubeVideoId(url) {
    if (!url) return "";
    const shortMatch = String(url).match(/youtu\.be\/([a-zA-Z0-9_-]{11})/);
    if (shortMatch) return shortMatch[1];
    const longMatch = String(url).match(/youtube\.com\/watch\?v=([a-zA-Z0-9_-]{11})/);
    if (longMatch) return longMatch[1];
    return "";
  }

  function closeYoutubeOverlay() {
    if (youtubeOverlay) youtubeOverlay.classList.add("hidden");
    if (youtubeIframe) youtubeIframe.src = "";
  }

  function openYoutubeOverlay() {
    const id = extractYoutubeVideoId(currentYoutubeUrl);
    if (!id || !youtubeOverlay || !youtubeIframe) return false;
    youtubeIframe.src = `https://www.youtube.com/embed/${id}?autoplay=1`;
    youtubeOverlay.classList.remove("hidden");
    return true;
  }

  function applySocialLinks(image) {
    currentYoutubeUrl = String(image?.latest_youtube || "").trim();
    setLinkState(xLink, String(image?.latest_x || "").trim());
    setLinkState(nostrLink, String(image?.latest_nostr || "").trim());
    setLinkState(youtubeLink, currentYoutubeUrl);
    if (youtubeLink) youtubeLink.dataset.youtube = currentYoutubeUrl;
    applyStandaloneFocusOrder();
  }

  function setCurrentImage(image, index) {
    currentImage = image || currentImage;
    currentIndex = Number.isInteger(index) ? index : currentIndex;
    document.title = `${currentImage.title || "Bitcoin Quantum Exposure"} | Wicked Smart Bitcoin`;
    if (modalImg) {
      modalImg.dataset.filename = currentImage.filename;
      modalImg.alt = currentImage.title || "";
    }
    applySocialLinks(currentImage);
    updateFavoriteButton();
  }

  async function loadImageList() {
    if (Array.isArray(imageListCache)) return imageListCache;
    if (!imageListPromise) {
      const url = normalizeJoinedPath(`${getPageBasePath()}/${IMAGE_LIST_URL}`);
      imageListPromise = fetch(url, { cache: "force-cache" })
        .then((response) => {
          if (!response.ok) throw new Error(`Image list request failed: ${response.status}`);
          return response.json();
        })
        .then((data) => {
          imageListCache = applyStoredDashboardGridOrder(Array.isArray(data) ? data : []);
          return imageListCache;
        })
        .catch((error) => {
          imageListPromise = null;
          throw error;
        });
    }
    return imageListPromise;
  }

  async function ensureCurrentImageFromList() {
    try {
      const list = await loadImageList();
      const index = list.findIndex((item) => String(item?.filename).toLowerCase() === STANDALONE_FILENAME);
      if (index >= 0) {
        setCurrentImage(list[index], index);
      }
    } catch (error) {
      console.warn("Standalone image list failed to load:", error);
    }
  }

  function showShell() {
    if (!modal) return;
    modal.style.display = "flex";
    modal.classList.add("embed-active");
    document.body.classList.add("modal-open");
    document.body.style.overflow = "hidden";
    if (modalEmbedWrap) modalEmbedWrap.hidden = false;
    if (modalEmbed && !modalEmbed.getAttribute("src")) {
      modalEmbed.setAttribute("src", window.WSBDashboardShare.buildDashboardSrc(DASHBOARD_URL));
    }
    if (modalImg) {
      modalImg.style.opacity = "0";
      modalImg.style.visibility = "hidden";
      modalImg.style.transform = "translate3d(-9999px,-9999px,0) scale(1)";
    }
  }

  function navigateToImage(filename) {
    window.location.href = getMainRouteUrl(filename);
  }

  function getRequestedStandaloneImage() {
    const params = new URLSearchParams(window.location.search || "");
    const raw = String(params.get("image") || "").trim();
    if (!raw) return null;
    return raw.endsWith(".png") ? raw : `${raw}.png`;
  }

  async function navigateRelative(delta) {
    try {
      const list = await loadImageList();
      if (!list.length) return;
      const navList = getFilteredNavigationList(list);
      if (!navList.length) return;
      const currentNavIndex = navList.findIndex((item) => String(item?.filename).toLowerCase() === String(currentImage.filename).toLowerCase());
      const baseIndex = currentNavIndex >= 0
        ? currentNavIndex
        : (delta >= 0 ? 0 : navList.length - 1);
      const nextIndex = (baseIndex + delta + navList.length) % navList.length;
      const target = navList[nextIndex];
      if (!target?.filename) return;
      navigateToImage(target.filename);
    } catch (error) {
      console.warn("Standalone navigation failed:", error);
    }
  }

  function getFilteredNavigationList(list) {
    const showArchivedDashboards = localStorage.getItem("showArchivedDashboards") !== "false";
    const showFavoritesOnly = parseStoredBoolean(localStorage.getItem("showFavoritesOnly"));
    const favorites = new Set(readFavorites());

    const filtered = list.filter((item) => {
      const filename = String(item?.filename || "").trim();
      if (!filename) return false;
      if (!showArchivedDashboards && item.archived === true) return false;
      if (showFavoritesOnly && !favorites.has(filename)) return false;
      return true;
    });

    const snapshot = readModalNavigationSnapshot();
    if (!snapshot.length) return filtered;

    const snapshotSet = new Set(snapshot);
    const candidates = filtered.filter((item) => snapshotSet.has(String(item?.filename || "").trim()));
    if (!candidates.length) return filtered;

    const candidateByFilename = new Map(candidates.map((item) => [String(item.filename), item]));
    const ordered = snapshot.map((filename) => candidateByFilename.get(filename)).filter(Boolean);
    if (!ordered.length) return filtered;

    const anchorFilename = String(currentImage?.filename || STANDALONE_FILENAME).trim();
    return ordered.some((item) => String(item?.filename || "").trim() === anchorFilename)
      ? ordered
      : filtered;
  }

  function readModalNavigationSnapshot() {
    try {
      const raw = sessionStorage.getItem(MODAL_NAV_SNAPSHOT_KEY);
      const parsed = raw ? JSON.parse(raw) : null;
      if (!parsed) return [];
      if (Array.isArray(parsed)) {
        sessionStorage.removeItem(MODAL_NAV_SNAPSHOT_KEY);
        return [];
      }
      if (typeof parsed !== "object" || parsed.version !== MODAL_NAV_SNAPSHOT_VERSION) return [];
      const snapshot = normalizeModalNavigationSnapshot(parsed.filenames);
      const anchorFilename = String(currentImage?.filename || STANDALONE_FILENAME).trim();
      if (anchorFilename && !snapshot.includes(anchorFilename)) return [];
      return snapshot;
    } catch (_) {
      return [];
    }
  }

  function normalizeModalNavigationSnapshot(snapshot) {
    if (!Array.isArray(snapshot) || !snapshot.length) return [];
    const seen = new Set();
    return snapshot
      .map((value) => String(value || "").trim())
      .filter((filename) => {
        if (!filename || seen.has(filename)) return false;
        seen.add(filename);
        return true;
      });
  }

  function parseStoredBoolean(value) {
    if (typeof value === "boolean") return value;
    const normalized = String(value == null ? "" : value).trim().toLowerCase();
    return normalized === "true" || normalized === "1" || normalized === "yes";
  }

  function toggleFavoriteFromModal() {
    const filename = currentImage.filename || STANDALONE_FILENAME;
    const favorites = readFavorites();
    const existingIndex = favorites.indexOf(filename);
    if (existingIndex >= 0) {
      favorites.splice(existingIndex, 1);
    } else {
      favorites.push(filename);
    }
    writeFavorites(favorites);
    updateFavoriteButton();
  }

  function closeModal() {
    try {
      const filename = String(currentImage?.filename || STANDALONE_FILENAME).trim();
      if (filename) {
        sessionStorage.setItem(GRID_FOCUS_RESTORE_KEY, filename);
      }
    } catch (_) {
      // Ignore storage failures.
    }
    try {
      sessionStorage.removeItem(MODAL_NAV_SNAPSHOT_KEY);
    } catch (_) {}
    window.location.href = getHomeUrl();
  }

  function prevImage() {
    navigateRelative(-1);
  }

  function nextImage() {
    navigateRelative(1);
  }

  let touchStartX = 0;
  let touchStartY = 0;

  function handleTouchStart(event) {
    const touch = event.changedTouches?.[0];
    if (!touch) return;
    touchStartX = touch.screenX;
    touchStartY = touch.screenY;
  }

  function isHorizontalSwipeDelta(deltaX, deltaY, threshold = 12) {
    return Math.abs(deltaX) > threshold && Math.abs(deltaX) > Math.abs(deltaY);
  }

  function handleTouchMove(event) {
    if (!modal || modal.style.display !== "flex") return;
    if (youtubeOverlay && !youtubeOverlay.classList.contains("hidden")) return;
    const touch = event.changedTouches?.[0] || event.touches?.[0];
    if (!touch) return;
    const deltaX = touch.screenX - touchStartX;
    const deltaY = touch.screenY - touchStartY;
    if (isHorizontalSwipeDelta(deltaX, deltaY)) event.preventDefault();
  }

  function handleTouchEnd(event) {
    if (!modal || modal.style.display !== "flex") return;
    if (youtubeOverlay && !youtubeOverlay.classList.contains("hidden")) return;
    const touch = event.changedTouches?.[0];
    if (!touch) return;
    const deltaX = touch.screenX - touchStartX;
    const deltaY = touch.screenY - touchStartY;
    if (!isHorizontalSwipeDelta(deltaX, deltaY)) return;
    event.preventDefault();
    const threshold = 50;
    if (Math.abs(deltaX) <= threshold) return;
    if (deltaX < 0) nextImage();
    else prevImage();
  }

  function bindSwipeGestures() {
    modal?.addEventListener("touchstart", handleTouchStart, { passive: true });
    modal?.addEventListener("touchmove", handleTouchMove, { passive: false });
    modal?.addEventListener("touchend", handleTouchEnd, { passive: false });
  }

  function handleKeydown(event) {
    if (youtubeOverlay && !youtubeOverlay.classList.contains("hidden")) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeYoutubeOverlay();
      }
      return;
    }
    if (!modal || modal.style.display !== "flex") return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeModal();
    }
  }

  function bindEvents() {
    youtubeLink?.addEventListener("click", (event) => {
      const href = youtubeLink.dataset.youtube || currentYoutubeUrl;
      if (!href) return;
      event.preventDefault();
      const opened = openYoutubeOverlay();
      if (!opened) {
        window.open(href, "_blank", "noopener");
      }
    });
    youtubeOverlayClose?.addEventListener("click", (event) => {
      event.preventDefault();
      closeYoutubeOverlay();
    });
    youtubeOverlay?.addEventListener("click", (event) => {
      if (event.target === youtubeOverlay) {
        closeYoutubeOverlay();
      }
    });
    window.addEventListener("message", (event) => {
      if (event.origin !== window.location.origin) return;
      if (event.source !== modalEmbed?.contentWindow) return;
      const data = event.data || {};
      if (data.type === "wsb-dashboard-swipe") {
        if (data.direction === "next") nextImage();
        else if (data.direction === "prev") prevImage();
        return;
      }
      if (data.type === "quantum-snapshot-report-modal") {
        setSnapshotReportShellState(!!data.open);
        return;
      }
    });
    document.addEventListener("keydown", handleKeydown);
    bindSwipeGestures();
  }

  async function init() {
    const requested = getRequestedStandaloneImage();
    if (requested && requested !== STANDALONE_FILENAME) {
      navigateToImage(requested);
      return;
    }

    if (requested === STANDALONE_FILENAME) {
      history.replaceState(null, "", getStandalonePath());
    }

    showShell();
    setSnapshotReportShellState(false);
    bindEvents();
    applyStandaloneFocusOrder();
    updateFavoriteButton();
    applySocialLinks(currentImage);
    ensureCurrentImageFromList();
  }

  window.closeModal = closeModal;
  window.prevImage = prevImage;
  window.nextImage = nextImage;
  window.toggleFavoriteFromModal = toggleFavoriteFromModal;

  init();
})();
