/**
 * ವಾಣಿ (Vaani) WebUI application router, live Service Status monitor & Now Playing bar.
 *
 * Manages four dedicated top-level views:
 *   - #youtube : YouTube URLs, Playlists, Queue Maintenance, Cache & Settings
 *   - #news    : Kids Science News (Messages, Timer, RSS Sources, Chimes & Preview)
 *   - #local   : Local File Playback, Uploads, Bluetooth, Service & Global Settings
 *   - #alexa   : Alexa Echo Control (Text Commands, Switches, Weather, Alarms/Reminders)
 */

import { api, toast } from "./api.js";
import { mountYouTubeView } from "./views/youtube.js?v=20261209a";
import { mountNewsView } from "./views/news.js";
import { mountLocalView } from "./views/local.js?v=20261209a";
import { mountAlexaView } from "./views/alexa.js";

const VIEWS = {
  youtube: mountYouTubeView,
  news: mountNewsView,
  local: mountLocalView,
  alexa: mountAlexaView,
};

let activeViewName = null;
let activeCleanup = null;
let activeRefresh = null;
let expectedTransition = null; // 'restarting' | 'stopping' | null
let wasOffline = false;

function resolveHashView() {
  const raw = (window.location.hash || "#youtube").replace(/^#/, "").split("/")[0].toLowerCase();
  return VIEWS[raw] ? raw : "youtube";
}

function updateNavHighlight(viewName) {
  document.querySelectorAll(".nav-tab").forEach((el) => {
    el.classList.toggle("active", el.dataset.view === viewName);
  });
}

function setMobileTopbarOpen(isOpen) {
  const topbar = document.getElementById("topbar");
  const toggleBtn = document.getElementById("mobile-topbar-toggle");
  const toggleIcon = document.getElementById("mobile-toggle-icon");
  const backdrop = document.getElementById("mobile-topbar-backdrop");
  const open = Boolean(isOpen);

  if (topbar) topbar.classList.toggle("mobile-open", open);
  if (backdrop) backdrop.classList.toggle("open", open);
  if (toggleBtn) {
    toggleBtn.classList.toggle("open", open);
    toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (toggleIcon) toggleIcon.textContent = open ? "✕" : "☰";
}

function setServiceBannerState(mode, title, detail) {
  const pill = document.getElementById("service-status-pill");
  const offlineBanner = document.getElementById("service-offline-banner");
  const offlineTitle = document.getElementById("offline-banner-title");
  const offlineDetail = document.getElementById("offline-banner-detail");
  const dot = document.getElementById("global-status-dot");
  const mobileDot = document.getElementById("mobile-status-dot");

  if (mobileDot) {
    mobileDot.className = `mobile-toggle-dot ${mode}`;
  }

  if (mode === "running") {
    if (pill) {
      pill.className = "service-pill running";
      pill.textContent = title || "● RUNNING";
    }
    if (offlineBanner) offlineBanner.style.display = "none";
    if (dot) dot.classList.add("active");
    return;
  }

  if (dot) dot.classList.remove("active");
  if (pill) {
    pill.className = `service-pill ${mode}`;
    pill.textContent = mode === "restarting" ? "● RESTARTING…" : "● STOPPED";
  }
  if (offlineBanner) offlineBanner.style.display = "block";
  if (offlineTitle) offlineTitle.textContent = title;
  if (offlineDetail) offlineDetail.innerHTML = detail;
}

async function navigateTo(viewName) {
  setMobileTopbarOpen(false);
  if (activeViewName === viewName) return;
  if (typeof activeCleanup === "function") {
    activeCleanup();
    activeCleanup = null;
  }
  activeRefresh = null;
  activeViewName = viewName;
  updateNavHighlight(viewName);

  const root = document.getElementById("view-root");
  root.innerHTML = `<div class="loading-state">Loading ${viewName} view…</div>`;
  try {
    const handle = await VIEWS[viewName](root, { refreshGlobalStatus });
    if (handle && typeof handle.cleanup === "function") {
      activeCleanup = handle.cleanup;
    }
    if (handle && typeof handle.refresh === "function") {
      activeRefresh = handle.refresh;
    }
  } catch (err) {
    root.innerHTML = `<div class="card"><p style="color:#ff7b6b">Failed to load view: ${err.message}</p></div>`;
  }
}

const BRAND_NAME = "ವಾಣಿ (Vaani)";

export async function refreshGlobalStatus() {
  try {
    const status = await api("/api/status");
    const svc = status.service || {};
    const pb = status.playback || {};
    const news = status.news || {};
    const target = status.audio_target || {};
    const brand = svc.display_name || BRAND_NAME;

    if (wasOffline) {
      wasOffline = false;
      expectedTransition = null;
      toast(`${brand} service is back online!`, "success");
      if (activeRefresh) activeRefresh();
    }

    const svcState = svc.state || "running";
    if (svcState === "restarting") {
      setServiceBannerState(
        "restarting",
        `${brand} service is restarting…`,
        " — Waiting for systemd to bring the server back up."
      );
    } else if (svcState === "stopping") {
      setServiceBannerState(
        "stopped",
        `${brand} service is stopping…`,
        " — Start again anytime via <code>./vaani-ctl start</code>."
      );
    } else {
      const modeTag = svc.systemd?.managed ? "systemd" : "local";
      setServiceBannerState(
        "running",
        `● RUNNING (${svc.uptime_label || "0s"})`
      );
      const pill = document.getElementById("service-status-pill");
      if (pill) {
        pill.title = `${brand} v${svc.version || ""} • PID ${svc.pid} • ${modeTag} • Boot: ${svc.systemd?.enabled_on_boot ? "enabled" : "manual"}`;
      }
    }

    const cfgBanner = document.getElementById("config-changed-banner");
    const cfgDetail = document.getElementById("config-banner-detail");
    if (cfgBanner) {
      cfgBanner.style.display = svc.pending_restart ? "block" : "none";
      if (svc.pending_restart && cfgDetail) {
        cfgDetail.textContent = ` (${svc.last_config_section || "settings"} at ${svc.last_config_change_at || "just now"}) — Live-reloaded into schedulers. Click Restart Service if you want a full systemd restart.`;
      }
    }

    const targetEl = document.getElementById("topbar-target");
    if (targetEl) {
      const dev = target.device_name || target.mac_address || target.backend || "Not configured";
      targetEl.textContent = `${target.backend || "bluetooth"} → ${dev}`;
    }

    const qBadge = document.getElementById("nav-queue-count");
    if (qBadge) {
      qBadge.textContent = String(pb.pending_count ?? 0);
      qBadge.classList.toggle("on", Boolean(pb.is_playing));
    }

    const nBadge = document.getElementById("nav-news-badge");
    if (nBadge) {
      nBadge.textContent = news.daemon_running ? "ON" : "OFF";
      nBadge.classList.toggle("on", Boolean(news.daemon_running));
    }

    const npInd = document.getElementById("np-indicator");
    const npTitle = document.getElementById("np-title");
    const npMeta = document.getElementById("np-meta");
    const npPauseBtn = document.getElementById("np-pause-btn");
    if (npInd) {
      npInd.classList.toggle("playing", Boolean(pb.is_playing && !pb.is_paused));
      npInd.classList.toggle("paused", Boolean(pb.is_playing && pb.is_paused));
    }
    if (npPauseBtn) {
      npPauseBtn.disabled = !pb.worker_active;
      npPauseBtn.textContent = pb.is_paused ? "▶ Resume" : "⏸ Pause";
      npPauseBtn.classList.toggle("active", Boolean(pb.is_paused));
    }
    if (pb.current_item) {
      const pauseLabel = pb.paused_for_announcement
        ? `[PAUSED — ${pb.pause_reason || "announcement"}] `
        : pb.is_paused
          ? "[PAUSED] "
          : "";
      npTitle.textContent = `${pauseLabel}${pb.current_item.title || pb.current_item.source}`;
      const parts = [
        pb.paused_for_announcement
          ? `PAUSED FOR ${(pb.pause_reason || "ANNOUNCEMENT").toUpperCase()}`
          : pb.is_paused
            ? "PAUSED"
            : "PLAYING",
        pb.current_item.source_type?.toUpperCase(),
        pb.current_item.uploader || "",
        `${pb.pending_count || 0} pending in queue`,
        `Repeat: ${pb.repeat_mode || "off"}`,
      ].filter(Boolean);
      npMeta.textContent = parts.join(" • ");
    } else {
      npTitle.textContent = "Idle — nothing playing";
      npMeta.textContent = pb.last_error
        ? `Last error: ${pb.last_error}`
        : `${pb.pending_count || 0} pending in queue • News scheduler ${news.daemon_running ? "ON" : "OFF"}`;
    }
  } catch {
    wasOffline = true;
    if (expectedTransition === "restarting") {
      setServiceBannerState(
        "restarting",
        `${BRAND_NAME} service is restarting…`,
        " — Waiting for systemd to finish restarting. This page will reconnect automatically."
      );
    } else {
      setServiceBannerState(
        "stopped",
        `${BRAND_NAME} service is STOPPED`,
        " — Server is not reachable. Start it anytime with <code>./vaani-ctl start</code> (auto-reconnecting…)."
      );
    }
  }
}

async function triggerServiceRestart() {
  if (!confirm(`Restart the ${BRAND_NAME} background service? (Active audio playback will pause/stop briefly.)`)) {
    return;
  }
  try {
    expectedTransition = "restarting";
    const res = await api("/api/service/restart", { method: "POST" });
    toast(res.message || `Restarting ${BRAND_NAME} service…`, "info");
    if (res.restarting) {
      setServiceBannerState(
        "restarting",
        `${BRAND_NAME} service is restarting…`,
        " — Waiting for systemd to bring the server back up."
      );
    } else {
      expectedTransition = null;
      await refreshGlobalStatus();
    }
  } catch (err) {
    expectedTransition = null;
    toast(err.message, "error");
  }
}

async function triggerServiceStop() {
  if (!confirm(`Stop the ${BRAND_NAME} systemd service? The WebUI and all schedulers will stop until started again.`)) {
    return;
  }
  try {
    expectedTransition = "stopping";
    const res = await api("/api/service/stop", { method: "POST" });
    toast(res.message || `Stopping ${BRAND_NAME} service…`, "info");
    setServiceBannerState(
      "stopped",
      `${BRAND_NAME} service is STOPPED`,
      " — Stopped on request. Start again anytime with <code>./vaani-ctl start</code>."
    );
  } catch (err) {
    expectedTransition = null;
    toast(err.message, "error");
  }
}

function bindGlobalControls() {
  const mobileToggle = document.getElementById("mobile-topbar-toggle");
  const mobileBackdrop = document.getElementById("mobile-topbar-backdrop");
  mobileToggle?.addEventListener("click", () => {
    const isOpen = document.getElementById("topbar")?.classList.contains("mobile-open");
    setMobileTopbarOpen(!isOpen);
  });
  mobileBackdrop?.addEventListener("click", () => setMobileTopbarOpen(false));
  document.querySelectorAll(".main-nav .nav-tab").forEach((el) => {
    el.addEventListener("click", () => setMobileTopbarOpen(false));
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") setMobileTopbarOpen(false);
  });
  const mobileMediaQuery = window.matchMedia(
    "(max-width: 960px), (hover: none) and (pointer: coarse) and (max-width: 1024px), (max-height: 520px)"
  );
  window.addEventListener("resize", () => {
    if (!mobileMediaQuery.matches) setMobileTopbarOpen(false);
  });

  document.getElementById("svc-restart-btn")?.addEventListener("click", triggerServiceRestart);
  document.getElementById("banner-restart-btn")?.addEventListener("click", triggerServiceRestart);
  document.getElementById("svc-stop-btn")?.addEventListener("click", triggerServiceStop);
  document.getElementById("offline-retry-btn")?.addEventListener("click", refreshGlobalStatus);

  document.getElementById("banner-dismiss-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/service/reload", { method: "POST" });
      await refreshGlobalStatus();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("np-play-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/youtube/queue/play", { method: "POST" });
      toast("Started queue playback", "success");
      await refreshGlobalStatus();
      if (activeRefresh) await activeRefresh();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("np-pause-btn")?.addEventListener("click", async () => {
    try {
      const res = await api("/api/youtube/queue/pause", { method: "POST" });
      toast(res.playback?.is_paused ? "Playback paused" : "Playback resumed", "info");
      await refreshGlobalStatus();
      if (activeRefresh) await activeRefresh();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("np-skip-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/youtube/queue/skip", { method: "POST" });
      toast("Skipped to next track", "info");
      await refreshGlobalStatus();
      if (activeRefresh) await activeRefresh();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  document.getElementById("np-stop-btn")?.addEventListener("click", async () => {
    try {
      await api("/api/youtube/queue/stop", { method: "POST" });
      toast("Stopped audio playback", "info");
      await refreshGlobalStatus();
      if (activeRefresh) await activeRefresh();
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

window.addEventListener("hashchange", () => {
  navigateTo(resolveHashView());
});

const PLAYER_DOCK_KEY = "vaani_player_dock";
const PLAYER_POS_KEY = "vaani_player_pos";
const PLAYER_MIN_KEY = "vaani_player_minimized";
const VALID_DOCK_MODES = new Set(["bottom", "left", "right", "detached"]);

function clampFloatingPlayerPosition(player, left, top) {
  const margin = 10;
  const rect = player.getBoundingClientRect();
  const width = rect.width || 320;
  const height = rect.height || 120;
  const maxLeft = Math.max(margin, window.innerWidth - width - margin);
  const maxTop = Math.max(margin, window.innerHeight - height - margin);
  return {
    left: Math.min(Math.max(margin, Math.round(left)), maxLeft),
    top: Math.min(Math.max(margin, Math.round(top)), maxTop),
  };
}

function applyDetachedPosition(left, top, { persist = true } = {}) {
  const player = document.getElementById("now-playing-bar");
  if (!player || player.dataset.dock !== "detached") return;
  const clamped = clampFloatingPlayerPosition(player, left, top);
  player.style.left = `${clamped.left}px`;
  player.style.top = `${clamped.top}px`;
  player.style.right = "auto";
  player.style.bottom = "auto";
  if (persist) {
    try {
      localStorage.setItem(PLAYER_POS_KEY, JSON.stringify(clamped));
    } catch {
      // Ignore storage errors in private mode
    }
  }
}

function setPlayerMinimized(minimized, { persist = true } = {}) {
  const player = document.getElementById("now-playing-bar");
  const minBtn = document.getElementById("np-minimize-btn");
  if (!player) return;
  const isMin = Boolean(minimized) && player.dataset.dock === "detached";
  player.classList.toggle("np-minimized", isMin);
  if (minBtn) minBtn.textContent = isMin ? "▴" : "▾";
  if (persist) {
    try {
      localStorage.setItem(PLAYER_MIN_KEY, isMin ? "1" : "0");
    } catch {
      // Ignore storage errors
    }
  }
  if (player.dataset.dock === "detached") {
    const rect = player.getBoundingClientRect();
    applyDetachedPosition(rect.left, rect.top, { persist: false });
  }
}

function applyPlayerDock(mode, { persist = true } = {}) {
  const targetMode = VALID_DOCK_MODES.has(mode) ? mode : "bottom";
  const player = document.getElementById("now-playing-bar");
  const shell = document.getElementById("app-shell");
  if (!player) return;

  player.dataset.dock = targetMode;
  if (shell) {
    shell.classList.remove(
      "player-dock-bottom",
      "player-dock-left",
      "player-dock-right",
      "player-dock-detached"
    );
    shell.classList.add(`player-dock-${targetMode}`);
  }

  document.querySelectorAll(".np-dock-btn[data-dock-target]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.dockTarget === targetMode);
  });

  if (targetMode !== "detached") {
    player.style.left = "";
    player.style.top = "";
    player.style.right = "";
    player.style.bottom = "";
    player.classList.remove("np-minimized");
  } else {
    let savedPos = null;
    try {
      savedPos = JSON.parse(localStorage.getItem(PLAYER_POS_KEY) || "null");
    } catch {
      savedPos = null;
    }
    const defaultLeft = Math.max(12, window.innerWidth - 360);
    const defaultTop = Math.max(76, window.innerHeight - 200);
    applyDetachedPosition(
      typeof savedPos?.left === "number" ? savedPos.left : defaultLeft,
      typeof savedPos?.top === "number" ? savedPos.top : defaultTop,
      { persist: false }
    );
    try {
      setPlayerMinimized(localStorage.getItem(PLAYER_MIN_KEY) === "1", { persist: false });
    } catch {
      setPlayerMinimized(false, { persist: false });
    }
  }

  if (persist) {
    try {
      localStorage.setItem(PLAYER_DOCK_KEY, targetMode);
    } catch {
      // Ignore storage errors
    }
  }
}

function bindPlayerDockAndDrag() {
  const player = document.getElementById("now-playing-bar");
  const handle = document.getElementById("np-drag-handle");
  const minBtn = document.getElementById("np-minimize-btn");
  if (!player) return;

  document.querySelectorAll(".np-dock-btn[data-dock-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyPlayerDock(btn.dataset.dockTarget, { persist: true });
    });
  });

  minBtn?.addEventListener("click", () => {
    setPlayerMinimized(!player.classList.contains("np-minimized"), { persist: true });
  });

  if (handle) {
    let dragging = false;
    let pointerId = null;
    let offsetX = 0;
    let offsetY = 0;

    handle.addEventListener("pointerdown", (ev) => {
      if (player.dataset.dock !== "detached") return;
      if (ev.button !== 0 && ev.pointerType === "mouse") return;
      const rect = player.getBoundingClientRect();
      dragging = true;
      pointerId = ev.pointerId;
      offsetX = ev.clientX - rect.left;
      offsetY = ev.clientY - rect.top;
      player.classList.add("dragging");
      try {
        handle.setPointerCapture(pointerId);
      } catch {
        // Ignore if unsupported
      }
      ev.preventDefault();
    });

    handle.addEventListener("pointermove", (ev) => {
      if (!dragging || ev.pointerId !== pointerId) return;
      applyDetachedPosition(ev.clientX - offsetX, ev.clientY - offsetY, { persist: false });
    });

    const endDrag = (ev) => {
      if (!dragging || (pointerId !== null && ev.pointerId !== pointerId)) return;
      dragging = false;
      player.classList.remove("dragging");
      try {
        handle.releasePointerCapture(pointerId);
      } catch {
        // Ignore
      }
      pointerId = null;
      const rect = player.getBoundingClientRect();
      applyDetachedPosition(rect.left, rect.top, { persist: true });
    };

    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);
  }

  window.addEventListener("resize", () => {
    if (player.dataset.dock === "detached") {
      const rect = player.getBoundingClientRect();
      applyDetachedPosition(rect.left, rect.top, { persist: false });
    }
  });

  let initialDock = "bottom";
  try {
    initialDock = localStorage.getItem(PLAYER_DOCK_KEY) || "bottom";
  } catch {
    initialDock = "bottom";
  }
  applyPlayerDock(initialDock, { persist: false });
}

function initApp() {
  bindGlobalControls();
  bindPlayerDockAndDrag();
  navigateTo(resolveHashView());
  refreshGlobalStatus();

  setInterval(() => {
    if (!document.hidden) {
      refreshGlobalStatus();
    }
  }, 3000);
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initApp);
} else {
  initApp();
}
