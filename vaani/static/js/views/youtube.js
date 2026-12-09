/**
 * View 1: YouTube, Playlists, Queue Maintenance, Cache Manager & Settings.
 */

import { api, esc, formatDuration, toast } from "../api.js";
import {
  assignTagsToItem,
  openTagPickerModal,
  parseTagInput,
  removeTagFromItem,
  renderItemTagsHtml,
  targetFromButton,
} from "../tags.js";

export async function mountYouTubeView(root, { refreshGlobalStatus }) {
  let activeSubtab = "queue"; // 'queue' | 'playlists' | 'cache' | 'tags' | 'settings'
  let queueData = { items: [], playback: {} };
  let playlists = [];
  let selectedPlaylistId = null;
  let selectedPlaylistDetail = null;
  let cacheData = { tracks: [], uploaders: [] };
  let cacheQuery = "";
  let cacheUploader = "";
  let cacheTag = "";
  let selectedCachePaths = new Set();
  let allTags = [];
  let selectedTagId = null; // null = All Tagged Tracks
  let tagSourceFilter = "";
  let tagItemQuery = "";
  let taggedItems = [];
  let ytSettings = { youtube: {}, ui_settings: {} };
  let previewEntries = [];
  let pollTimer = null;

  async function loadTaggedItems() {
    const qs = new URLSearchParams();
    if (selectedTagId !== null) qs.set("tag_id", String(selectedTagId));
    if (tagSourceFilter) qs.set("source_type", tagSourceFilter);
    if (tagItemQuery) qs.set("q", tagItemQuery);
    const res = await api(`/api/tags/items?${qs.toString()}`);
    taggedItems = res.items || [];
  }

  async function loadAll() {
    const cacheQs = new URLSearchParams();
    if (cacheQuery) cacheQs.set("q", cacheQuery);
    if (cacheUploader) cacheQs.set("uploader", cacheUploader);
    if (cacheTag) cacheQs.set("tag", cacheTag);

    const [qRes, pRes, cRes, sRes, tRes] = await Promise.all([
      api("/api/youtube/queue"),
      api("/api/youtube/playlists"),
      api(`/api/youtube/cache?${cacheQs.toString()}`),
      api("/api/youtube/settings"),
      api("/api/tags"),
    ]);
    queueData = qRes;
    playlists = pRes.playlists || [];
    cacheData = cRes;
    ytSettings = sRes;
    allTags = tRes.tags || [];

    if (selectedTagId !== null && !allTags.some((t) => t.id === selectedTagId)) {
      selectedTagId = null;
    }

    if (selectedPlaylistId) {
      const stillExists = playlists.some((p) => p.id === selectedPlaylistId);
      if (stillExists) {
        const detail = await api(`/api/youtube/playlists/${selectedPlaylistId}`);
        selectedPlaylistDetail = detail.playlist;
      } else {
        selectedPlaylistId = null;
        selectedPlaylistDetail = null;
      }
    } else if (playlists.length > 0 && activeSubtab === "playlists") {
      selectedPlaylistId = playlists[0].id;
      const detail = await api(`/api/youtube/playlists/${selectedPlaylistId}`);
      selectedPlaylistDetail = detail.playlist;
    }

    if (activeSubtab === "tags") {
      await loadTaggedItems();
    }
    render();
  }

  async function refreshQueueOnly() {
    try {
      queueData = await api("/api/youtube/queue");
      if (activeSubtab === "queue") {
        renderQueueListIntoDom();
      }
    } catch {
      // ignore transient poll errors
    }
  }

  function renderQueueListHtml() {
    const items = queueData.items || [];
    const pb = queueData.playback || {};
    const repeatLabel = { off: "Repeat: Off", all: "Repeat: All", one: "Repeat: One" }[
      pb.repeat_mode || "off"
    ];

    const controlsHtml = `
      <div class="inline-row" style="margin-bottom: 12px;">
        <button class="btn btn-success btn-sm" data-action="queue-play">▶ Play Queue</button>
        <button class="btn btn-secondary btn-sm btn-toggle ${pb.is_paused ? "active" : ""}" data-action="queue-pause" ${!pb.worker_active ? "disabled" : ""}>
          ${pb.is_paused ? "▶ Resume" : "⏸ Pause"}
        </button>
        <button class="btn btn-secondary btn-sm" data-action="queue-skip">⏭ Skip</button>
        <button class="btn btn-danger btn-sm" data-action="queue-stop">■ Stop</button>
        <button class="btn btn-ghost btn-sm btn-toggle ${pb.shuffle ? "active" : ""}" data-action="toggle-shuffle">
          🔀 Shuffle: ${pb.shuffle ? "ON" : "OFF"}
        </button>
        <button class="btn btn-ghost btn-sm btn-toggle ${pb.repeat_mode && pb.repeat_mode !== "off" ? "active" : ""}" data-action="cycle-repeat">
          🔁 ${repeatLabel}
        </button>
        <span style="flex:1"></span>
        <button class="btn btn-ghost btn-sm" data-action="queue-clear-completed">Clear Played</button>
        <button class="btn btn-danger btn-sm" data-action="queue-clear-all">Clear Queue</button>
      </div>
    `;

    if (items.length === 0) {
      return `${controlsHtml}<div class="empty-state">Queue is empty. Add a YouTube URL above, pick from Cache, or play a saved Playlist.</div>`;
    }

    const rows = items
      .map((item, idx) => {
        const isPlaying = item.status === "playing";
        const statusLabel = isPlaying && pb.is_paused ? "paused" : item.status;
        return `
          <div class="list-row ${isPlaying ? "is-playing" : ""}">
            <div class="list-main">
              <div class="list-title">
                <span class="mono" style="color:var(--text-muted); margin-right:6px;">#${idx + 1}</span>
                ${esc(item.title)}
              </div>
              <div class="list-meta">
                <span class="badge badge-${esc(isPlaying && pb.is_paused ? "warn" : item.status)}">${esc(statusLabel)}</span>
                <span class="badge badge-${esc(item.source_type)}">${esc(item.source_type)}</span>
                ${item.uploader ? `<span>${esc(item.uploader)}</span>` : ""}
                ${item.duration_seconds ? `<span>${formatDuration(item.duration_seconds)}</span>` : ""}
                ${item.video_id ? `<span class="mono">[${esc(item.video_id)}]</span>` : ""}
                ${item.error_message ? `<span style="color:#ff7b6b">${esc(item.error_message)}</span>` : ""}
              </div>
              ${renderItemTagsHtml(item)}
            </div>
            <div class="list-actions">
              <button class="btn btn-secondary btn-xs" data-action="q-play-item" data-id="${item.id}" title="${isPlaying && pb.is_paused ? "Resume track" : "Play this track now"}">▶</button>
              <button class="btn btn-ghost btn-xs" data-action="q-move" data-dir="up" data-id="${item.id}" ${idx === 0 ? "disabled" : ""} title="Move Up">↑</button>
              <button class="btn btn-ghost btn-xs" data-action="q-move" data-dir="down" data-id="${item.id}" ${idx === items.length - 1 ? "disabled" : ""} title="Move Down">↓</button>
              <button class="btn btn-danger btn-xs" data-action="q-delete" data-id="${item.id}" title="Remove from queue (stops if playing)">✕</button>
            </div>
          </div>
        `;
      })
      .join("");

    return `${controlsHtml}<div class="item-list">${rows}</div>`;
  }

  function renderQueueListIntoDom() {
    const slot = root.querySelector("#yt-queue-container");
    if (slot) slot.innerHTML = renderQueueListHtml();
    const pb = queueData.playback || {};
    const pbVal = root.querySelector("#yt-stat-playback-val");
    const pbDet = root.querySelector("#yt-stat-playback-detail");
    const qVal = root.querySelector("#yt-stat-queue-val");
    const qDet = root.querySelector("#yt-stat-queue-detail");
    if (pbVal) pbVal.textContent = pb.is_paused ? "Paused" : pb.is_playing ? "Playing" : "Idle";
    if (pbDet) pbDet.textContent = pb.current_item ? pb.current_item.title : "Ready for next track";
    if (qVal) qVal.textContent = `${pb.pending_count ?? 0} pending`;
    if (qDet) qDet.textContent = `${pb.total_count ?? 0} total item(s) in queue`;
  }

  function renderAddUrlCard() {
    const plOptions = playlists
      .map((p) => `<option value="${p.id}">${esc(p.name)} (${p.item_count})</option>`)
      .join("");

    const previewHtml =
      previewEntries.length > 0
        ? `
          <div style="margin-top:12px;">
            <div class="field-hint" style="margin-bottom:6px;">Resolved Preview (${previewEntries.length} track${previewEntries.length === 1 ? "" : "s"}):</div>
            <div class="item-list" style="max-height:220px; overflow:auto;">
              ${previewEntries
                .map(
                  (e, i) => `
                  <div class="list-row">
                    <div class="list-main">
                      <div class="list-title">${i + 1}. ${esc(e.title)}</div>
                      <div class="list-meta">
                        <span class="badge ${e.cached ? "badge-cached" : "badge-youtube"}">${e.cached ? "CACHED" : "DOWNLOAD"}</span>
                        ${e.uploader ? `<span>${esc(e.uploader)}</span>` : ""}
                        <span>${esc(e.duration_label || "—")}</span>
                      </div>
                    </div>
                  </div>
                `
                )
                .join("")}
            </div>
          </div>
        `
        : "";

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Add YouTube URL or Playlist</h2>
            <div class="card-subtitle">Paste any YouTube video or playlist link to preview, enqueue, play immediately, or cache offline as MP3.</div>
          </div>
        </div>
        <div class="stack" style="gap:12px;">
          <div class="inline-row">
            <input type="url" id="yt-url-input" class="inline-grow" placeholder="https://www.youtube.com/watch?v=... or playlist URL" />
            <label class="checkbox-row" title="Expand all entries if URL is a playlist">
              <input type="checkbox" id="yt-allow-playlist" />
              <span>Expand Playlist</span>
            </label>
          </div>

          <div class="inline-row">
            <button class="btn btn-primary btn-sm" data-action="yt-add" data-mode="enqueue">+ Add to Queue</button>
            <button class="btn btn-success btn-sm" data-action="yt-add" data-mode="play_now">▶ Play Now</button>
            <button class="btn btn-secondary btn-sm" data-action="yt-add" data-mode="play_next">⤴ Play Next</button>
            <button class="btn btn-secondary btn-sm" data-action="yt-add" data-mode="download_only">⬇ Cache Only</button>
            <button class="btn btn-ghost btn-sm" data-action="yt-preview">🔍 Preview URL</button>
          </div>

          <details class="collapsible">
            <summary>Advanced Options (Tags, Save to Playlist, Cache Policy, Volume, Chimes)</summary>
            <div class="form-grid" style="margin-top:10px;">
              <div class="field">
                <label>Tags (comma-separated)</label>
                <input type="text" id="yt-add-tags" list="yt-tags-datalist" placeholder="e.g. Kids, Sleep, Carnatic" />
                <datalist id="yt-tags-datalist">
                  ${allTags.map((t) => `<option value="${esc(t.name)}"></option>`).join("")}
                </datalist>
              </div>
              <div class="field">
                <label>Also add to Saved Playlist</label>
                <select id="yt-target-playlist">
                  <option value="">(None)</option>
                  ${plOptions}
                </select>
              </div>
              <div class="field">
                <label>Cache Policy</label>
                <select id="yt-keep-cache">
                  <option value="">Use default from config</option>
                  <option value="true">Keep in local MP3 cache</option>
                  <option value="false">Delete newly downloaded MP3 after play</option>
                </select>
              </div>
              <div class="field">
                <label>Echo Volume (0.0 – 1.0)</label>
                <input type="number" id="yt-volume" min="0" max="1" step="0.05" placeholder="Default" />
              </div>
              <div class="field">
                <label>Sink Volume % (0 – 150)</label>
                <input type="number" id="yt-sink-volume" min="0" max="150" step="5" placeholder="Default" />
              </div>
              <div class="field">
                <label>Chimes Before</label>
                <input type="number" id="yt-chimes-before" min="0" max="10" value="0" />
              </div>
              <div class="field">
                <label>Chimes After</label>
                <input type="number" id="yt-chimes-after" min="0" max="10" value="0" />
              </div>
            </div>
          </details>
          ${previewHtml}
        </div>
      </div>
    `;
  }

  function renderPlaylistsPanel() {
    const leftHtml = `
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Saved Playlists (${playlists.length})</h2>
        </div>
        <div class="stack" style="gap:10px; margin-bottom:14px;">
          <input type="text" id="pl-new-name" placeholder="New playlist name…" />
          <input type="text" id="pl-new-desc" placeholder="Optional description…" />
          <button class="btn btn-primary btn-sm" data-action="pl-create">+ Create Playlist</button>
        </div>
        <div class="item-list">
          ${
            playlists.length === 0
              ? `<div class="empty-state">No playlists yet.</div>`
              : playlists
                  .map(
                    (p) => `
                  <div class="list-row ${p.id === selectedPlaylistId ? "is-selected" : ""}" style="cursor:pointer;" data-action="pl-select" data-id="${p.id}">
                    <div class="list-main">
                      <div class="list-title">${esc(p.name)}</div>
                      <div class="list-meta">
                        <span>${p.item_count} track${p.item_count === 1 ? "" : "s"}</span>
                        ${p.description ? `<span>${esc(p.description)}</span>` : ""}
                      </div>
                    </div>
                    <div class="list-actions">
                      <button class="btn btn-success btn-xs" data-action="pl-play" data-id="${p.id}" title="Replace queue & play">▶</button>
                      <button class="btn btn-danger btn-xs" data-action="pl-delete" data-id="${p.id}" title="Delete playlist">✕</button>
                    </div>
                  </div>
                `
                  )
                  .join("")
          }
        </div>
      </div>
    `;

    let rightHtml = `<div class="card"><div class="empty-state">Select or create a playlist to manage its tracks.</div></div>`;
    if (selectedPlaylistDetail) {
      const pl = selectedPlaylistDetail;
      const items = pl.items || [];
      rightHtml = `
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">${esc(pl.name)}</h2>
              <div class="card-subtitle">${esc(pl.description || "No description")} • ${items.length} track(s)</div>
            </div>
            <div class="inline-row">
              <button class="btn btn-success btn-sm" data-action="pl-play" data-id="${pl.id}">▶ Play All</button>
              <button class="btn btn-secondary btn-sm" data-action="pl-play-shuffle" data-id="${pl.id}">🔀 Shuffle Play</button>
              <button class="btn btn-ghost btn-sm" data-action="pl-enqueue" data-id="${pl.id}">+ Append to Queue</button>
            </div>
          </div>

          <div class="inline-row" style="margin-bottom:14px;">
            <input type="url" id="pl-add-url" class="inline-grow" placeholder="Add YouTube video or playlist URL to '${esc(pl.name)}'…" />
            <label class="checkbox-row">
              <input type="checkbox" id="pl-add-expand" />
              <span>Expand Playlist</span>
            </label>
            <button class="btn btn-primary btn-sm" data-action="pl-add-item" data-id="${pl.id}">+ Add URL</button>
          </div>

          <div class="item-list">
            ${
              items.length === 0
                ? `<div class="empty-state">Playlist is empty. Add YouTube URLs above or click "+ Playlist" on any cached MP3.</div>`
                : items
                    .map(
                      (it, idx) => `
                    <div class="list-row">
                      <div class="list-main">
                        <div class="list-title">
                          <span class="mono" style="color:var(--text-muted); margin-right:6px;">${idx + 1}.</span>
                          ${esc(it.title)}
                        </div>
                        <div class="list-meta">
                          <span class="badge badge-${esc(it.source_type)}">${esc(it.source_type)}</span>
                          ${it.uploader ? `<span>${esc(it.uploader)}</span>` : ""}
                          ${it.duration_seconds ? `<span>${formatDuration(it.duration_seconds)}</span>` : ""}
                        </div>
                        ${renderItemTagsHtml(it)}
                      </div>
                      <div class="list-actions">
                        <button class="btn btn-ghost btn-xs" data-action="pl-item-move" data-dir="up" data-pid="${pl.id}" data-iid="${it.id}" ${idx === 0 ? "disabled" : ""}>↑</button>
                        <button class="btn btn-ghost btn-xs" data-action="pl-item-move" data-dir="down" data-pid="${pl.id}" data-iid="${it.id}" ${idx === items.length - 1 ? "disabled" : ""}>↓</button>
                        <button class="btn btn-danger btn-xs" data-action="pl-item-delete" data-pid="${pl.id}" data-iid="${it.id}">✕</button>
                      </div>
                    </div>
                  `
                    )
                    .join("")
            }
          </div>
        </div>
      `;
    }

    return `<div class="grid-sidebar">${leftHtml}${rightHtml}</div>`;
  }

  function renderCachePanel() {
    const tracks = cacheData.tracks || [];
    const uploaders = cacheData.uploaders || [];
    const plOptions = playlists
      .map((p) => `<option value="${p.id}">${esc(p.name)}</option>`)
      .join("");

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Cached MP3 Library (${cacheData.filtered_tracks ?? tracks.length} / ${cacheData.total_tracks ?? tracks.length})</h2>
            <div class="card-subtitle mono">${esc(cacheData.cache_dir || "")} • Total: ${esc(cacheData.total_size_label || "0 MB")}</div>
          </div>
          <div class="inline-row">
            <input type="number" id="cache-prune-max" min="1" placeholder="Max files" style="width:110px;" value="${esc(ytSettings.youtube?.max_cache_files ?? "")}" />
            <button class="btn btn-secondary btn-sm" data-action="cache-prune">✂ Prune Oldest</button>
          </div>
        </div>

        <div class="inline-row" style="margin-bottom:12px;">
          <input type="text" id="cache-search" class="inline-grow" placeholder="Search title, uploader, or video ID…" value="${esc(cacheQuery)}" />
          <select id="cache-uploader" style="width:190px;">
            <option value="">All Uploaders (${uploaders.length})</option>
            ${uploaders
              .map(
                (u) =>
                  `<option value="${esc(u)}" ${u === cacheUploader ? "selected" : ""}>${esc(u)}</option>`
              )
              .join("")}
          </select>
          <select id="cache-tag" style="width:170px;">
            <option value="">All Tags (${allTags.length})</option>
            ${allTags
              .map(
                (t) =>
                  `<option value="${esc(t.name)}" ${t.name.toLowerCase() === cacheTag.toLowerCase() ? "selected" : ""}>#${esc(t.name)} (${t.item_count})</option>`
              )
              .join("")}
          </select>
          <button class="btn btn-secondary btn-sm" data-action="cache-search-btn">Filter</button>
          <button class="btn btn-ghost btn-sm" data-action="cache-refresh">↻ Refresh</button>
        </div>

        <div class="inline-row" style="margin-bottom:12px; padding:8px 10px; background:var(--bg-elev); border-radius:6px; border:1px solid var(--border);">
          <label class="checkbox-row">
            <input type="checkbox" id="cache-select-all" ${tracks.length > 0 && selectedCachePaths.size === tracks.length ? "checked" : ""} />
            <span>Select All (${selectedCachePaths.size} selected)</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="cache-del-queue" checked />
            <span>Also remove from Queue</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="cache-del-playlists" />
            <span>Also remove from Playlists</span>
          </label>
          <span style="flex:1"></span>
          <button class="btn btn-secondary btn-sm" data-action="cache-tag-selected" ${selectedCachePaths.size === 0 ? "disabled" : ""}>
            🏷 Tag Selected (${selectedCachePaths.size})
          </button>
          <button class="btn btn-danger btn-sm" data-action="cache-delete-selected" ${selectedCachePaths.size === 0 ? "disabled" : ""}>
            🗑 Delete Selected (${selectedCachePaths.size})
          </button>
        </div>

        ${
          tracks.length === 0
            ? `<div class="empty-state">No cached MP3 files match your filter.</div>`
            : `
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th style="width:32px;"></th>
                      <th>Title</th>
                      <th>Uploader</th>
                      <th>Size</th>
                      <th style="text-align:right;">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${tracks
                      .map((t) => {
                        const checked = selectedCachePaths.has(t.path);
                        return `
                          <tr>
                            <td><input type="checkbox" class="cache-row-cb" data-path="${esc(t.path)}" ${checked ? "checked" : ""} /></td>
                            <td>
                              <div class="list-title">${esc(t.title)}</div>
                              ${t.video_id ? `<div class="mono" style="color:var(--text-muted)">[${esc(t.video_id)}]</div>` : ""}
                              ${renderItemTagsHtml(t, { defaultSourceType: "cached" })}
                            </td>
                            <td>${esc(t.uploader)}</td>
                            <td class="mono">${esc(t.size_label)}</td>
                            <td style="text-align:right;">
                              <div class="inline-row" style="justify-content:flex-end;">
                                <button class="btn btn-success btn-xs" data-action="cache-play" data-path="${esc(t.path)}" data-title="${esc(t.title)}" data-uploader="${esc(t.uploader)}" data-vid="${esc(t.video_id)}">▶ Play</button>
                                <button class="btn btn-secondary btn-xs" data-action="cache-enqueue" data-path="${esc(t.path)}" data-title="${esc(t.title)}" data-uploader="${esc(t.uploader)}" data-vid="${esc(t.video_id)}">+ Queue</button>
                                ${
                                  playlists.length > 0
                                    ? `<select class="cache-pl-select" style="width:auto; padding:2px 6px; font-size:11.5px;" data-path="${esc(t.path)}" data-title="${esc(t.title)}" data-uploader="${esc(t.uploader)}" data-vid="${esc(t.video_id)}"><option value="">+ Playlist…</option>${plOptions}</select>`
                                    : ""
                                }
                                <button class="btn btn-danger btn-xs" data-action="cache-delete-one" data-path="${esc(t.path)}" title="Delete MP3 from disk & stop if playing">🗑</button>
                              </div>
                            </td>
                          </tr>
                        `;
                      })
                      .join("")}
                  </tbody>
                </table>
              </div>
            `
        }
      </div>
    `;
  }

  function renderTagsPanel() {
    const selectedTag = selectedTagId !== null ? allTags.find((t) => t.id === selectedTagId) : null;
    const totalTaggedCount = allTags.reduce((acc, t) => acc + (t.item_count || 0), 0);

    const leftHtml = `
      <div class="card">
        <div class="card-header">
          <h2 class="card-title">Tags (${allTags.length})</h2>
        </div>
        <div class="inline-row" style="margin-bottom:14px;">
          <input type="text" id="tag-new-name" class="inline-grow" placeholder="New tag name (e.g. Sleep, Kids)…" />
          <button class="btn btn-primary btn-sm" data-action="tag-create">+ Add</button>
        </div>
        <div class="item-list">
          <div class="list-row ${selectedTagId === null ? "is-selected" : ""}" style="cursor:pointer;" data-action="tag-select" data-id="">
            <div class="list-main">
              <div class="list-title">🏷 All Tagged Media</div>
              <div class="list-meta"><span>YouTube, Cached MP3 &amp; Local files (${totalTaggedCount} tag link${totalTaggedCount === 1 ? "" : "s"})</span></div>
            </div>
          </div>
          ${
            allTags.length === 0
              ? `<div class="empty-state">No tags yet. Create one above or click <strong>+ Tag</strong> on any YouTube, Cached MP3, or Local audio track.</div>`
              : allTags
                  .map(
                    (t) => `
                  <div class="list-row ${t.id === selectedTagId ? "is-selected" : ""}" style="cursor:pointer;" data-action="tag-select" data-id="${t.id}">
                    <div class="list-main">
                      <div class="list-title">#${esc(t.name)}</div>
                      <div class="list-meta"><span>${t.item_count} track${t.item_count === 1 ? "" : "s"}</span></div>
                    </div>
                    <div class="list-actions">
                      <button class="btn btn-success btn-xs" data-action="tag-play" data-id="${t.id}" ${t.item_count === 0 ? "disabled" : ""} title="Play all tracks with #${esc(t.name)}">▶</button>
                      <button class="btn btn-ghost btn-xs" data-action="tag-rename" data-id="${t.id}" data-name="${esc(t.name)}" title="Rename tag">✎</button>
                      <button class="btn btn-danger btn-xs" data-action="tag-delete" data-id="${t.id}" data-name="${esc(t.name)}" title="Delete tag globally">✕</button>
                    </div>
                  </div>
                `
                  )
                  .join("")
          }
        </div>
      </div>
    `;

    const rightHeaderActions = selectedTag
      ? `
        <div class="inline-row">
          <button class="btn btn-success btn-sm" data-action="tag-play" data-id="${selectedTag.id}" ${taggedItems.length === 0 ? "disabled" : ""}>▶ Play All</button>
          <button class="btn btn-secondary btn-sm" data-action="tag-play-shuffle" data-id="${selectedTag.id}" ${taggedItems.length === 0 ? "disabled" : ""}>🔀 Shuffle Play</button>
          <button class="btn btn-ghost btn-sm" data-action="tag-enqueue" data-id="${selectedTag.id}" ${taggedItems.length === 0 ? "disabled" : ""}>+ Enqueue All</button>
        </div>
      `
      : "";

    const rightHtml = `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">${selectedTag ? `#${esc(selectedTag.name)}` : "All Tagged Media"} (${taggedItems.length})</h2>
            <div class="card-subtitle">Unified across YouTube URLs, Cached MP3s, Playlists &amp; Local Audio Files (saved in SQLite).</div>
          </div>
          ${rightHeaderActions}
        </div>

        <div class="inline-row" style="margin-bottom:12px;">
          <input type="text" id="tag-items-search" class="inline-grow" placeholder="Search tagged tracks by title, uploader, path, or tag…" value="${esc(tagItemQuery)}" />
          <select id="tag-items-source" style="width:165px;">
            <option value="" ${tagSourceFilter === "" ? "selected" : ""}>All Sources</option>
            <option value="youtube" ${tagSourceFilter === "youtube" ? "selected" : ""}>YouTube</option>
            <option value="cached" ${tagSourceFilter === "cached" ? "selected" : ""}>Cached MP3</option>
            <option value="local" ${tagSourceFilter === "local" ? "selected" : ""}>Local File</option>
          </select>
          <button class="btn btn-secondary btn-sm" data-action="tag-filter-apply">Filter</button>
        </div>

        <div class="item-list">
          ${
            taggedItems.length === 0
              ? `<div class="empty-state">No tagged tracks match this filter. Click <strong>+ Tag</strong> on tracks in Queue, Cached MP3s, Playlists, or Local Files.</div>`
              : taggedItems
                  .map(
                    (it) => `
                  <div class="list-row">
                    <div class="list-main">
                      <div class="list-title">${esc(it.title)}</div>
                      <div class="list-meta">
                        <span class="badge badge-${esc(it.source_type)}">${esc(it.source_type)}</span>
                        ${it.uploader ? `<span>${esc(it.uploader)}</span>` : ""}
                        ${it.duration_seconds ? `<span>${formatDuration(it.duration_seconds)}</span>` : ""}
                        ${it.video_id ? `<span class="mono">[${esc(it.video_id)}]</span>` : ""}
                      </div>
                      ${renderItemTagsHtml(it)}
                    </div>
                    <div class="list-actions">
                      <button
                        class="btn btn-success btn-xs"
                        data-action="tag-item-play"
                        data-source-type="${esc(it.source_type)}"
                        data-source="${esc(it.source)}"
                        data-local-path="${esc(it.local_path || "")}"
                        data-title="${esc(it.title)}"
                        data-uploader="${esc(it.uploader || "")}"
                        data-vid="${esc(it.video_id || "")}"
                      >▶ Play</button>
                      <button
                        class="btn btn-secondary btn-xs"
                        data-action="tag-item-enqueue"
                        data-source-type="${esc(it.source_type)}"
                        data-source="${esc(it.source)}"
                        data-local-path="${esc(it.local_path || "")}"
                        data-title="${esc(it.title)}"
                        data-uploader="${esc(it.uploader || "")}"
                        data-vid="${esc(it.video_id || "")}"
                      >+ Queue</button>
                    </div>
                  </div>
                `
                  )
                  .join("")
          }
        </div>
      </div>
    `;

    return `<div class="grid-sidebar">${leftHtml}${rightHtml}</div>`;
  }

  function renderSettingsPanel() {
    const yt = ytSettings.youtube || {};
    const ui = ytSettings.ui_settings || {};
    return `
      <form id="yt-settings-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">YouTube Extraction &amp; Cache Settings</h2>
              <div class="card-subtitle">Saved directly to <code>config.json → audio.youtube</code>.</div>
            </div>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>MP3 Cache Directory</label>
              <input type="text" name="cache_dir" value="${esc(yt.cache_dir || "~/Music/yt-dlp")}" required />
            </div>
            <div class="field">
              <label>MP3 Audio Quality (0 = best, 9 = smallest)</label>
              <input type="text" name="audio_quality" value="${esc(yt.audio_quality ?? "0")}" />
            </div>
            <div class="field">
              <label>Max Cached Files (leave blank for unlimited)</label>
              <input type="number" name="max_cache_files" min="1" value="${esc(yt.max_cache_files ?? "")}" placeholder="Unlimited" />
            </div>
            <div class="field">
              <label>Download Timeout (seconds)</label>
              <input type="number" name="download_timeout_seconds" min="30" max="3600" value="${esc(yt.download_timeout_seconds ?? 300)}" />
            </div>
          </div>
          <div class="inline-row" style="margin-top:14px; gap:18px;">
            <label class="checkbox-row"><input type="checkbox" name="keep_cache" ${yt.keep_cache !== false ? "checked" : ""} /> Keep downloaded MP3s in cache</label>
            <label class="checkbox-row"><input type="checkbox" name="embed_thumbnail" ${yt.embed_thumbnail !== false ? "checked" : ""} /> Embed JPEG Cover Art</label>
            <label class="checkbox-row"><input type="checkbox" name="embed_metadata" ${yt.embed_metadata !== false ? "checked" : ""} /> Embed ID3 Metadata</label>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Queue Playback Preferences</h2>
              <div class="card-subtitle">Stored in SQLite (<code>data/webui.db</code>).</div>
            </div>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Default Repeat Mode</label>
              <select name="repeat_mode">
                <option value="off" ${ui.repeat_mode === "off" ? "selected" : ""}>Off</option>
                <option value="all" ${ui.repeat_mode === "all" ? "selected" : ""}>Repeat All</option>
                <option value="one" ${ui.repeat_mode === "one" ? "selected" : ""}>Repeat One</option>
              </select>
            </div>
          </div>
          <div class="inline-row" style="margin-top:14px; gap:18px;">
            <label class="checkbox-row"><input type="checkbox" name="shuffle" ${ui.shuffle ? "checked" : ""} /> Shuffle Queue</label>
            <label class="checkbox-row"><input type="checkbox" name="keep_connected_between_tracks" ${ui.keep_connected_between_tracks !== false ? "checked" : ""} /> Keep Bluetooth connected between queued tracks</label>
            <label class="checkbox-row"><input type="checkbox" name="auto_play_on_enqueue" ${ui.auto_play_on_enqueue ? "checked" : ""} /> Auto-start playback when adding items to an idle queue</label>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save YouTube &amp; Queue Settings</button>
        </div>
      </form>
    `;
  }

  function render() {
    const pb = queueData.playback || {};
    root.innerHTML = `
      <div class="view-header">
        <div>
          <h1>YouTube, Playlists &amp; Queue</h1>
          <p>Stream YouTube links &amp; playlists, manage your playback queue, curate saved playlists, and maintain your local MP3 cache.</p>
        </div>
      </div>

      <div class="stat-row">
        <div class="stat-tile">
          <div class="stat-label">Playback</div>
          <div class="stat-value" id="yt-stat-playback-val">${pb.is_paused ? "Paused" : pb.is_playing ? "Playing" : "Idle"}</div>
          <div class="stat-detail" id="yt-stat-playback-detail">${pb.current_item ? esc(pb.current_item.title) : "Ready for next track"}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Queue</div>
          <div class="stat-value" id="yt-stat-queue-val">${pb.pending_count ?? 0} pending</div>
          <div class="stat-detail" id="yt-stat-queue-detail">${pb.total_count ?? 0} total item(s) in queue</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Saved Playlists</div>
          <div class="stat-value">${playlists.length}</div>
          <div class="stat-detail">Stored in SQLite</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">MP3 Cache</div>
          <div class="stat-value">${cacheData.total_tracks ?? 0} tracks</div>
          <div class="stat-detail">${esc(cacheData.total_size_label || "0 MB")}</div>
        </div>
      </div>

      <div class="subtabs">
        <button class="subtab ${activeSubtab === "queue" ? "active" : ""}" data-subtab="queue">▶ Queue &amp; Add URL</button>
        <button class="subtab ${activeSubtab === "playlists" ? "active" : ""}" data-subtab="playlists">☰ Saved Playlists (${playlists.length})</button>
        <button class="subtab ${activeSubtab === "cache" ? "active" : ""}" data-subtab="cache">💾 Cached MP3s (${cacheData.total_tracks ?? 0})</button>
        <button class="subtab ${activeSubtab === "tags" ? "active" : ""}" data-subtab="tags">🏷 Tags (${allTags.length})</button>
        <button class="subtab ${activeSubtab === "settings" ? "active" : ""}" data-subtab="settings">⚙ YouTube Settings</button>
      </div>

      <div class="stack">
        ${
          activeSubtab === "queue"
            ? `
              ${renderAddUrlCard()}
              <div class="card">
                <div class="card-header">
                  <div>
                    <h2 class="card-title">Playback Queue</h2>
                    <div class="card-subtitle">Reorder, jump to any track, or remove items (even while playing).</div>
                  </div>
                </div>
                <div id="yt-queue-container">${renderQueueListHtml()}</div>
              </div>
            `
            : activeSubtab === "playlists"
              ? renderPlaylistsPanel()
              : activeSubtab === "cache"
                ? renderCachePanel()
                : activeSubtab === "tags"
                  ? renderTagsPanel()
                  : renderSettingsPanel()
        }
      </div>
    `;
  }

  async function onRootClick(ev) {
    const subtabBtn = ev.target.closest("[data-subtab]");
    if (subtabBtn && root.contains(subtabBtn)) {
      activeSubtab = subtabBtn.dataset.subtab;
      await loadAll();
      return;
    }

    const el = ev.target.closest("[data-action]");
    if (!el || !root.contains(el) || el.disabled) return;
    ev.stopPropagation();
    const action = el.dataset.action;
    try {
      if (action === "yt-preview") {
        const url = root.querySelector("#yt-url-input")?.value.trim();
        if (!url) return toast("Enter a YouTube URL first", "error");
        const allowPlaylist = Boolean(root.querySelector("#yt-allow-playlist")?.checked);
        el.disabled = true;
        toast("Resolving URL metadata via yt-dlp…", "info");
        const res = await api("/api/youtube/resolve", {
          method: "POST",
          body: { url, allow_playlist: allowPlaylist },
        });
        previewEntries = res.entries || [];
        toast(`Resolved ${previewEntries.length} track(s)`, "success");
        render();
      } else if (action === "yt-add") {
        const url = root.querySelector("#yt-url-input")?.value.trim();
        if (!url) return toast("Enter a YouTube URL first", "error");
        const mode = el.dataset.mode;
        const allowPlaylist = Boolean(root.querySelector("#yt-allow-playlist")?.checked);
        const keepRaw = root.querySelector("#yt-keep-cache")?.value;
        const plIdRaw = root.querySelector("#yt-target-playlist")?.value;
        const volRaw = root.querySelector("#yt-volume")?.value;
        const sinkVolRaw = root.querySelector("#yt-sink-volume")?.value;
        const cbRaw = root.querySelector("#yt-chimes-before")?.value;
        const caRaw = root.querySelector("#yt-chimes-after")?.value;
        const addTags = parseTagInput(root.querySelector("#yt-add-tags")?.value || "");
        el.disabled = true;
        toast(
          mode === "download_only"
            ? "Downloading MP3 to cache…"
            : "Resolving & adding YouTube URL…",
          "info"
        );
        const res = await api("/api/youtube/add", {
          method: "POST",
          body: {
            url,
            allow_playlist: allowPlaylist,
            mode,
            keep_cache: keepRaw === "" ? null : keepRaw === "true",
            playlist_id: plIdRaw ? Number(plIdRaw) : null,
            volume_level: volRaw !== "" && volRaw !== undefined ? Number(volRaw) : null,
            sink_volume_percent:
              sinkVolRaw !== "" && sinkVolRaw !== undefined ? Number(sinkVolRaw) : null,
            chimes_before: Number(cbRaw || 0),
            chimes_after: Number(caRaw || 0),
            tags: addTags,
          },
        });
        previewEntries = [];
        toast(`Done: ${res.count} track(s) processed (${mode})`, "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "queue-play") {
        await api("/api/youtube/queue/play", { method: "POST" });
        toast("Queue playback started", "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "queue-pause") {
        const res = await api("/api/youtube/queue/pause", { method: "POST" });
        toast(res.playback?.is_paused ? "Playback paused" : "Playback resumed", "info");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "queue-skip") {
        await api("/api/youtube/queue/skip", { method: "POST" });
        toast("Skipped current track", "info");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "queue-stop") {
        await api("/api/youtube/queue/stop", { method: "POST" });
        toast("Stopped playback", "info");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "toggle-shuffle") {
        const next = !queueData.playback?.shuffle;
        await api("/api/youtube/queue/controls", {
          method: "PATCH",
          body: { shuffle: next },
        });
        await loadAll();
      } else if (action === "cycle-repeat") {
        const order = ["off", "all", "one"];
        const cur = queueData.playback?.repeat_mode || "off";
        const next = order[(order.indexOf(cur) + 1) % order.length];
        await api("/api/youtube/queue/controls", {
          method: "PATCH",
          body: { repeat_mode: next },
        });
        await loadAll();
      } else if (action === "queue-clear-completed") {
        const res = await api("/api/youtube/queue/clear", {
          method: "POST",
          body: { scope: "completed" },
        });
        toast(`Cleared ${res.removed} completed item(s)`, "info");
        await loadAll();
      } else if (action === "queue-clear-all") {
        if (!confirm("Stop playback and clear the entire queue?")) return;
        await api("/api/youtube/queue/clear", {
          method: "POST",
          body: { scope: "all" },
        });
        toast("Queue cleared", "info");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "q-play-item") {
        await api(`/api/youtube/queue/${el.dataset.id}/play`, { method: "POST" });
        toast("Playing selected track", "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "q-move") {
        await api(`/api/youtube/queue/${el.dataset.id}/move`, {
          method: "POST",
          body: { direction: el.dataset.dir },
        });
        await loadAll();
      } else if (action === "q-delete") {
        await api(`/api/youtube/queue/${el.dataset.id}`, { method: "DELETE" });
        toast("Removed item from queue", "info");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "pl-create") {
        const name = root.querySelector("#pl-new-name")?.value.trim();
        const description = root.querySelector("#pl-new-desc")?.value.trim() || "";
        if (!name) return toast("Enter a playlist name", "error");
        const res = await api("/api/youtube/playlists", {
          method: "POST",
          body: { name, description },
        });
        selectedPlaylistId = res.playlist.id;
        toast(`Created playlist '${name}'`, "success");
        await loadAll();
      } else if (action === "pl-select") {
        selectedPlaylistId = Number(el.dataset.id);
        await loadAll();
      } else if (action === "pl-delete") {
        if (!confirm("Delete this saved playlist?")) return;
        await api(`/api/youtube/playlists/${el.dataset.id}`, { method: "DELETE" });
        toast("Playlist deleted", "info");
        await loadAll();
      } else if (action === "pl-play" || action === "pl-play-shuffle" || action === "pl-enqueue") {
        const res = await api(`/api/youtube/playlists/${el.dataset.id}/play`, {
          method: "POST",
          body: {
            replace_queue: action !== "pl-enqueue",
            shuffle: action === "pl-play-shuffle",
            start_playback: action !== "pl-enqueue",
          },
        });
        toast(
          action === "pl-enqueue"
            ? `Appended ${res.enqueued_count} tracks to queue`
            : `Playing '${res.playlist_name}' (${res.enqueued_count} tracks)`,
          "success"
        );
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "pl-add-item") {
        const url = root.querySelector("#pl-add-url")?.value.trim();
        if (!url) return toast("Enter a YouTube URL", "error");
        const allowPlaylist = Boolean(root.querySelector("#pl-add-expand")?.checked);
        el.disabled = true;
        const res = await api(`/api/youtube/playlists/${el.dataset.id}/items`, {
          method: "POST",
          body: { source_type: "youtube", source: url, allow_playlist: allowPlaylist },
        });
        toast(`Added ${res.added_count} track(s) to playlist`, "success");
        await loadAll();
      } else if (action === "pl-item-delete") {
        await api(
          `/api/youtube/playlists/${el.dataset.pid}/items/${el.dataset.iid}`,
          { method: "DELETE" }
        );
        toast("Removed track from playlist", "info");
        await loadAll();
      } else if (action === "pl-item-move") {
        const items = selectedPlaylistDetail?.items || [];
        const ids = items.map((i) => i.id);
        const iid = Number(el.dataset.iid);
        const idx = ids.indexOf(iid);
        if (el.dataset.dir === "up" && idx > 0) {
          [ids[idx - 1], ids[idx]] = [ids[idx], ids[idx - 1]];
        } else if (el.dataset.dir === "down" && idx >= 0 && idx < ids.length - 1) {
          [ids[idx + 1], ids[idx]] = [ids[idx], ids[idx + 1]];
        }
        await api(`/api/youtube/playlists/${el.dataset.pid}/items/reorder`, {
          method: "PUT",
          body: { ordered_ids: ids },
        });
        await loadAll();
      } else if (action === "cache-search-btn" || action === "cache-refresh") {
        cacheQuery = root.querySelector("#cache-search")?.value.trim() || "";
        cacheUploader = root.querySelector("#cache-uploader")?.value || "";
        cacheTag = root.querySelector("#cache-tag")?.value || "";
        selectedCachePaths.clear();
        await loadAll();
      } else if (action === "cache-tag-selected") {
        const tracks = (cacheData.tracks || []).filter((t) => selectedCachePaths.has(t.path));
        if (!tracks.length) return;
        const picked = await openTagPickerModal({
          heading: `Tag ${tracks.length} Selected Track${tracks.length === 1 ? "" : "s"}`,
          subtitle: "Tags are saved in SQLite and shared across Queue, Playlists & Library.",
          allTags,
        });
        if (!picked) return;
        await api("/api/tags/bulk-assign", {
          method: "POST",
          body: {
            tags: picked,
            items: tracks.map((t) => ({
              source_type: "cached",
              source: t.path,
              local_path: t.path,
              title: t.title,
              uploader: t.uploader || "",
              video_id: t.video_id || "",
              media_key: t.media_key || null,
            })),
          },
        });
        toast(`Tagged ${tracks.length} track(s) with ${picked.map((t) => `#${t}`).join(", ")}`, "success");
        await loadAll();
      } else if (action === "tag-add-item") {
        const target = targetFromButton(el);
        const picked = await openTagPickerModal({
          heading: "Add Tags",
          subtitle: target.title || target.source,
          allTags,
          currentTags: target.current_tags,
        });
        if (!picked) return;
        await assignTagsToItem(target, picked);
        toast(`Added ${picked.map((t) => `#${t}`).join(", ")}`, "success");
        await loadAll();
      } else if (action === "tag-remove-item") {
        await removeTagFromItem(el.dataset.mediaKey, el.dataset.tagId, el.dataset.tagName);
        toast(`Removed #${el.dataset.tagName}`, "info");
        await loadAll();
      } else if (action === "tag-create") {
        const name = root.querySelector("#tag-new-name")?.value.trim();
        if (!name) return toast("Enter a tag name", "error");
        const res = await api("/api/tags", {
          method: "POST",
          body: { name },
        });
        selectedTagId = res.tag.id;
        toast(`Created tag #${res.tag.name}`, "success");
        await loadAll();
      } else if (action === "tag-select") {
        selectedTagId = el.dataset.id ? Number(el.dataset.id) : null;
        await loadAll();
      } else if (action === "tag-rename") {
        const currentName = el.dataset.name || "";
        const nextName = prompt(`Rename tag '#${currentName}':`, currentName);
        if (!nextName || nextName.trim() === currentName) return;
        await api(`/api/tags/${el.dataset.id}`, {
          method: "PATCH",
          body: { name: nextName.trim() },
        });
        toast(`Renamed tag to #${nextName.trim()}`, "success");
        await loadAll();
      } else if (action === "tag-delete") {
        const name = el.dataset.name || "";
        if (!confirm(`Delete tag '#${name}' from all tracks?`)) return;
        await api(`/api/tags/${el.dataset.id}`, { method: "DELETE" });
        toast(`Deleted tag #${name}`, "info");
        await loadAll();
      } else if (action === "tag-play" || action === "tag-play-shuffle" || action === "tag-enqueue") {
        const res = await api(`/api/tags/${el.dataset.id}/play`, {
          method: "POST",
          body: {
            replace_queue: action !== "tag-enqueue",
            shuffle: action === "tag-play-shuffle",
            start_playback: action !== "tag-enqueue",
            source_type: tagSourceFilter || null,
          },
        });
        toast(
          action === "tag-enqueue"
            ? `Appended ${res.enqueued_count} track(s) from #${res.tag_name} to queue`
            : `Playing #${res.tag_name} (${res.enqueued_count} tracks)`,
          "success"
        );
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "tag-filter-apply") {
        tagItemQuery = root.querySelector("#tag-items-search")?.value.trim() || "";
        tagSourceFilter = root.querySelector("#tag-items-source")?.value || "";
        await loadAll();
      } else if (action === "tag-item-play" || action === "tag-item-enqueue") {
        const mode = action === "tag-item-play" ? "play_now" : "enqueue";
        await api("/api/youtube/queue", {
          method: "POST",
          body: {
            mode,
            items: [
              {
                source_type: el.dataset.sourceType || "cached",
                source: el.dataset.source,
                local_path: el.dataset.localPath || "",
                title: el.dataset.title,
                uploader: el.dataset.uploader || "",
                video_id: el.dataset.vid || "",
              },
            ],
          },
        });
        toast(mode === "play_now" ? `Playing '${el.dataset.title}'` : `Queued '${el.dataset.title}'`, "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "cache-play" || action === "cache-enqueue") {
        const mode = action === "cache-play" ? "play_now" : "enqueue";
        await api("/api/youtube/queue", {
          method: "POST",
          body: {
            mode,
            items: [
              {
                source_type: "cached",
                source: el.dataset.path,
                local_path: el.dataset.path,
                title: el.dataset.title,
                uploader: el.dataset.uploader || "",
                video_id: el.dataset.vid || "",
              },
            ],
          },
        });
        toast(mode === "play_now" ? `Playing '${el.dataset.title}'` : `Queued '${el.dataset.title}'`, "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "cache-delete-one") {
        if (!confirm("Delete this cached MP3 from disk? (Stops playback if currently playing)")) return;
        const rmQ = Boolean(root.querySelector("#cache-del-queue")?.checked ?? true);
        const rmPl = Boolean(root.querySelector("#cache-del-playlists")?.checked ?? false);
        const res = await api("/api/youtube/cache/delete", {
          method: "POST",
          body: {
            paths: [el.dataset.path],
            remove_from_queue: rmQ,
            remove_from_playlists: rmPl,
          },
        });
        selectedCachePaths.delete(el.dataset.path);
        toast(`Deleted ${res.deleted_count} file(s) from cache`, "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "cache-delete-selected") {
        const paths = Array.from(selectedCachePaths);
        if (!paths.length) return;
        if (!confirm(`Delete ${paths.length} selected MP3 file(s) from disk?`)) return;
        const rmQ = Boolean(root.querySelector("#cache-del-queue")?.checked ?? true);
        const rmPl = Boolean(root.querySelector("#cache-del-playlists")?.checked ?? false);
        const res = await api("/api/youtube/cache/delete", {
          method: "POST",
          body: {
            paths,
            remove_from_queue: rmQ,
            remove_from_playlists: rmPl,
          },
        });
        selectedCachePaths.clear();
        toast(`Deleted ${res.deleted_count} file(s) from cache`, "success");
        await loadAll();
        await refreshGlobalStatus();
      } else if (action === "cache-prune") {
        const maxVal = Number(root.querySelector("#cache-prune-max")?.value);
        if (!maxVal || maxVal < 1) return toast("Enter a valid max file count (>= 1)", "error");
        const res = await api("/api/youtube/cache/prune", {
          method: "POST",
          body: { max_files: maxVal },
        });
        toast(`Pruned ${res.removed_count} oldest cached file(s)`, "success");
        await loadAll();
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      el.disabled = false;
    }
  }

  async function onRootChange(ev) {
    const target = ev.target;
    if (target.id === "cache-tag" || target.id === "cache-uploader") {
      cacheQuery = root.querySelector("#cache-search")?.value.trim() || "";
      cacheUploader = root.querySelector("#cache-uploader")?.value || "";
      cacheTag = root.querySelector("#cache-tag")?.value || "";
      selectedCachePaths.clear();
      await loadAll();
      return;
    }
    if (target.id === "tag-items-source") {
      tagItemQuery = root.querySelector("#tag-items-search")?.value.trim() || "";
      tagSourceFilter = target.value || "";
      await loadAll();
      return;
    }
    if (target.id === "cache-select-all") {
      selectedCachePaths.clear();
      if (target.checked) {
        (cacheData.tracks || []).forEach((t) => selectedCachePaths.add(t.path));
      }
      render();
      return;
    }
    if (target.classList?.contains("cache-row-cb")) {
      if (target.checked) selectedCachePaths.add(target.dataset.path);
      else selectedCachePaths.delete(target.dataset.path);
      render();
      return;
    }
    if (target.classList?.contains("cache-pl-select")) {
      const pid = Number(target.value);
      if (!pid) return;
      try {
        await api(`/api/youtube/playlists/${pid}/items`, {
          method: "POST",
          body: {
            source_type: "cached",
            source: target.dataset.path,
            title: target.dataset.title,
            uploader: target.dataset.uploader || "",
            video_id: target.dataset.vid || "",
          },
        });
        toast(`Added '${target.dataset.title}' to playlist`, "success");
        target.value = "";
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    }
  }

  async function onRootSubmit(ev) {
    if (ev.target?.id !== "yt-settings-form") return;
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const maxFilesRaw = String(fd.get("max_cache_files") || "").trim();
    const payload = {
      cache_dir: String(fd.get("cache_dir") || "").trim(),
      audio_quality: String(fd.get("audio_quality") || "0").trim(),
      download_timeout_seconds: Number(fd.get("download_timeout_seconds") || 300),
      keep_cache: fd.get("keep_cache") === "on",
      embed_thumbnail: fd.get("embed_thumbnail") === "on",
      embed_metadata: fd.get("embed_metadata") === "on",
      max_cache_files: maxFilesRaw ? Number(maxFilesRaw) : null,
      clear_max_cache_files: !maxFilesRaw,
      repeat_mode: String(fd.get("repeat_mode") || "off"),
      shuffle: fd.get("shuffle") === "on",
      keep_connected_between_tracks: fd.get("keep_connected_between_tracks") === "on",
      auto_play_on_enqueue: fd.get("auto_play_on_enqueue") === "on",
    };
    try {
      await api("/api/youtube/settings", { method: "PUT", body: payload });
      toast("YouTube & queue settings saved", "success");
      await loadAll();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // Bind delegated listeners once on mount so partial DOM polls never drop handlers
  root.addEventListener("click", onRootClick);
  root.addEventListener("change", onRootChange);
  root.addEventListener("submit", onRootSubmit);

  await loadAll();
  pollTimer = setInterval(() => {
    if (!document.hidden && activeSubtab === "queue") {
      refreshQueueOnly();
    }
  }, 3000);

  return {
    refresh: loadAll,
    cleanup() {
      if (pollTimer) clearInterval(pollTimer);
      root.removeEventListener("click", onRootClick);
      root.removeEventListener("change", onRootChange);
      root.removeEventListener("submit", onRootSubmit);
    },
  };
}
