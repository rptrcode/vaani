/**
 * View 3: Local File Playback, Uploads, Bluetooth & Global/Home Assistant Settings.
 */

import { api, esc, toast } from "../api.js";
import {
  assignTagsToItem,
  openTagPickerModal,
  removeTagFromItem,
  renderItemTagsHtml,
  targetFromButton,
} from "../tags.js";

export async function mountLocalView(root, { refreshGlobalStatus }) {
  let activeSubtab = "files"; // 'files' | 'bluetooth' | 'ha' | 'logs'
  let localDirs = [];
  let browseData = null;
  let currentPath = "";
  let fileQuery = "";
  let fileTagFilter = "";
  let allTags = [];
  let settingsData = { audio: {}, home_assistant: {} };
  let btScanResult = null;
  let dryRunPlan = null;
  let historyItems = [];
  let historyFilter = "";
  let activeLogKey = "service";
  let logData = { lines: [], path: "" };
  let serviceInfo = null;

  async function loadBrowse(path = currentPath, probeDurations = false) {
    const qs = new URLSearchParams();
    if (path) qs.set("path", path);
    if (fileQuery) qs.set("q", fileQuery);
    if (fileTagFilter) qs.set("tag", fileTagFilter);
    if (probeDurations) qs.set("probe_durations", "true");
    browseData = await api(`/api/local/browse?${qs.toString()}`);
    currentPath = browseData.current_path;
  }

  async function loadAll() {
    const [dirsRes, setRes, tagsRes] = await Promise.all([
      api("/api/local/dirs"),
      api("/api/local/settings"),
      api("/api/tags"),
    ]);
    localDirs = dirsRes.dirs || [];
    settingsData = setRes;
    allTags = tagsRes.tags || [];

    try {
      await loadBrowse(currentPath);
    } catch {
      await loadBrowse("");
    }

    if (activeSubtab === "logs") {
      await loadLogsAndHistory();
    }
    render();
  }

  async function loadLogsAndHistory() {
    const hqs = historyFilter ? `?category=${encodeURIComponent(historyFilter)}` : "";
    const [hRes, lRes, svcRes] = await Promise.all([
      api(`/api/history${hqs}`),
      api(`/api/logs?log=${encodeURIComponent(activeLogKey)}&lines=120`),
      api("/api/service/status"),
    ]);
    historyItems = hRes.items || [];
    logData = lRes;
    serviceInfo = svcRes;
  }

  function getPlaybackOverrides() {
    const volRaw = root.querySelector("#local-vol")?.value;
    const sinkRaw = root.querySelector("#local-sink-vol")?.value;
    const discRaw = root.querySelector("#local-disc")?.value;
    const cbRaw = root.querySelector("#local-chimes-before")?.value;
    const caRaw = root.querySelector("#local-chimes-after")?.value;
    return {
      volume_level: volRaw !== "" && volRaw !== undefined ? Number(volRaw) : null,
      sink_volume_percent: sinkRaw !== "" && sinkRaw !== undefined ? Number(sinkRaw) : null,
      disconnect_after: discRaw === "" || discRaw === undefined ? null : discRaw === "true",
      chimes_before: Number(cbRaw || 0),
      chimes_after: Number(caRaw || 0),
    };
  }

  function renderFilesPanel() {
    const dirs = browseData?.directories || [];
    const files = browseData?.files || [];

    const planHtml = dryRunPlan
      ? `
        <div class="card" style="border-color: rgba(79,140,255,0.45);">
          <div class="card-header">
            <h2 class="card-title">Dry-Run Playback Plan</h2>
            <button class="btn btn-ghost btn-xs" data-action="close-plan">✕ Close</button>
          </div>
          <div class="preview-box">
            <strong>File:</strong> ${esc(dryRunPlan.source)}<br />
            <strong>Duration:</strong> ${esc(dryRunPlan.duration_label)}<br />
            <strong>Target:</strong> ${esc(dryRunPlan.device_name)} (${esc(dryRunPlan.mac_address)}) via ${esc(dryRunPlan.backend)}<br />
            <strong>Options:</strong> auto_connect=${String(dryRunPlan.auto_connect)}, disconnect_after=${String(dryRunPlan.disconnect_after)}, restore_default_sink=${String(dryRunPlan.restore_default_sink)}, sink_volume=${dryRunPlan.sink_volume_percent ?? "default"}
          </div>
        </div>
      `
      : "";

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Play Direct Path or Upload Audio File</h2>
            <div class="card-subtitle">Play any local MP3/WAV/M4A/OGG/FLAC path or upload an audio file from your phone/computer into <code>data/uploads/</code>.</div>
          </div>
        </div>

        <div class="stack" style="gap:12px;">
          <div class="inline-row">
            <input type="text" id="direct-file-path" class="inline-grow" placeholder="/path/to/audio.mp3" />
            <button class="btn btn-success btn-sm" data-action="play-direct" data-mode="play_now">▶ Play Now</button>
            <button class="btn btn-secondary btn-sm" data-action="play-direct" data-mode="enqueue">+ Queue</button>
            <button class="btn btn-ghost btn-sm" data-action="play-direct" data-mode="dry_run">👁 Dry Run</button>
          </div>

          <div class="inline-row" style="padding:10px 12px; background:var(--bg-elev); border-radius:6px; border:1px solid var(--border);">
            <input type="file" id="upload-audio-input" accept=".mp3,.wav,.m4a,.ogg,.flac,.aac,.opus,.wma,.webm" />
            <input type="text" id="upload-audio-tags" list="local-tags-datalist" placeholder="Optional tags (e.g. Kids, Sleep)…" style="width:220px;" />
            <datalist id="local-tags-datalist">
              ${allTags.map((t) => `<option value="${esc(t.name)}"></option>`).join("")}
            </datalist>
            <button class="btn btn-primary btn-sm" data-action="upload-file" data-play="false">⬆ Upload to Library</button>
            <button class="btn btn-success btn-sm" data-action="upload-file" data-play="true">⬆ Upload &amp; Play Now</button>
          </div>

          <details class="collapsible">
            <summary>Per-Playback Overrides (Echo Volume, Sink Volume %, Bluetooth Disconnect, Chimes)</summary>
            <div class="form-grid" style="margin-top:10px;">
              <div class="field">
                <label>Echo Volume (0.0 – 1.0)</label>
                <input type="number" id="local-vol" min="0" max="1" step="0.05" placeholder="Default" />
              </div>
              <div class="field">
                <label>PipeWire Sink Volume % (0 – 150)</label>
                <input type="number" id="local-sink-vol" min="0" max="150" step="5" placeholder="Default" />
              </div>
              <div class="field">
                <label>Bluetooth After Playback</label>
                <select id="local-disc">
                  <option value="">Use config default</option>
                  <option value="true">Disconnect after</option>
                  <option value="false">Keep connected</option>
                </select>
              </div>
              <div class="field">
                <label>Chimes Before</label>
                <input type="number" id="local-chimes-before" min="0" max="10" value="0" />
              </div>
              <div class="field">
                <label>Chimes After</label>
                <input type="number" id="local-chimes-after" min="0" max="10" value="0" />
              </div>
            </div>
          </details>
        </div>
      </div>

      ${planHtml}

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Local Audio Browser</h2>
            <div class="card-subtitle mono">${esc(currentPath)}</div>
          </div>
          <div class="inline-row">
            <button class="btn btn-ghost btn-sm" data-action="bookmark-current">★ Bookmark Folder</button>
            <button class="btn btn-secondary btn-sm" data-action="probe-durations">⏱ Probe Durations</button>
          </div>
        </div>

        <div class="chip-list" style="margin-bottom:12px;">
          ${localDirs
            .map(
              (d) => `
              <span class="chip">
                <a href="javascript:void(0)" data-action="goto-dir" data-path="${esc(d.path)}" style="color:var(--text);">📁 ${esc(d.label)}</a>
                <button type="button" data-action="del-bookmark" data-id="${d.id}" title="Remove bookmark">×</button>
              </span>
            `
            )
            .join("")}
        </div>

        <div class="inline-row" style="margin-bottom:12px;">
          <button class="btn btn-secondary btn-sm" data-action="goto-parent" ${!browseData?.parent_path ? "disabled" : ""}>⬆ Up</button>
          <input type="text" id="browse-path-input" class="inline-grow mono" value="${esc(currentPath)}" />
          <input type="text" id="browse-filter-input" placeholder="Filter files…" value="${esc(fileQuery)}" style="width:160px;" />
          <select id="browse-tag-filter" style="width:165px;">
            <option value="">All Tags (${allTags.length})</option>
            ${allTags
              .map(
                (t) =>
                  `<option value="${esc(t.name)}" ${t.name.toLowerCase() === fileTagFilter.toLowerCase() ? "selected" : ""}>#${esc(t.name)} (${t.item_count})</option>`
              )
              .join("")}
          </select>
          <button class="btn btn-primary btn-sm" data-action="browse-go">Go</button>
        </div>

        <div class="item-list">
          ${dirs
            .map(
              (d) => `
              <div class="list-row" style="cursor:pointer;" data-action="goto-dir" data-path="${esc(d.path)}">
                <div class="list-main">
                  <div class="list-title" title="${esc(d.name)}">📁 ${esc(d.name)}/</div>
                </div>
                <div class="list-actions">
                  <span class="badge badge-played">FOLDER</span>
                </div>
              </div>
            `
            )
            .join("")}

          ${files
            .map(
              (f) => `
              <div class="list-row">
                <div class="list-main">
                  <div class="list-title" title="${esc(f.name)}">♫ ${esc(f.name)}</div>
                  <div class="list-meta">
                    <span class="badge badge-local">${esc(f.extension.replace(".", "").toUpperCase())}</span>
                    <span class="mono">${esc(f.size_label)}</span>
                    ${f.duration_label ? `<span>${esc(f.duration_label)}</span>` : ""}
                  </div>
                  ${renderItemTagsHtml(f, { defaultSourceType: "local" })}
                </div>
                <div class="list-actions">
                  <button class="btn btn-success btn-xs" data-action="file-play" data-mode="play_now" data-path="${esc(f.path)}">▶ Play</button>
                  <button class="btn btn-secondary btn-xs" data-action="file-play" data-mode="enqueue" data-path="${esc(f.path)}">+ Queue</button>
                  <button class="btn btn-ghost btn-xs" data-action="file-play" data-mode="dry_run" data-path="${esc(f.path)}">👁 Plan</button>
                  ${
                    f.deletable
                      ? `<button class="btn btn-danger btn-xs" data-action="delete-upload" data-path="${esc(f.path)}" title="Delete uploaded file">🗑</button>`
                      : ""
                  }
                </div>
              </div>
            `
            )
            .join("")}

          ${
            dirs.length === 0 && files.length === 0
              ? `<div class="empty-state">No subfolders or supported audio files in this directory.</div>`
              : ""
          }
        </div>
      </div>
    `;
  }

  function renderBluetoothPanel() {
    const audio = settingsData.audio || {};
    const bt = audio.bluetooth || {};

    const scanHtml = btScanResult
      ? btScanResult.ok
        ? `
          <div class="item-list" style="margin-top:10px;">
            ${
              btScanResult.devices.length === 0
                ? `<div class="empty-state">No paired Bluetooth devices returned by <code>bluetoothctl devices</code>.</div>`
                : btScanResult.devices
                    .map(
                      (dev) => `
                    <div class="list-row">
                      <div class="list-main">
                        <div class="list-title">${esc(dev.name)}</div>
                        <div class="list-meta mono">${esc(dev.mac)}</div>
                      </div>
                      <button type="button" class="btn btn-primary btn-xs" data-action="pick-bt-device" data-mac="${esc(dev.mac)}" data-name="${esc(dev.name)}">Use This Device</button>
                    </div>
                  `
                    )
                    .join("")
            }
          </div>
        `
        : `<div class="preview-box" style="margin-top:10px; color:#ff7b6b;">${esc(btScanResult.error)}</div>`
      : "";

    return `
      <form id="bt-settings-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Paired Bluetooth Devices</h2>
              <div class="card-subtitle">Query Linux <code>bluetoothctl devices</code> and populate MAC &amp; Device Name in one click.</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="scan-bt">📡 Scan Paired Devices</button>
          </div>
          ${scanHtml || `<div class="field-hint">Click "Scan Paired Devices" to inspect devices paired with this host.</div>`}
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Audio Backend &amp; Bluetooth Settings</h2>
              <div class="card-subtitle">Saved directly to <code>config.json → audio</code>.</div>
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label>Audio Backend</label>
              <select name="backend">
                <option value="bluetooth" ${audio.backend === "bluetooth" ? "selected" : ""}>bluetooth (Local PipeWire/PulseAudio A2DP)</option>
                <option value="mymedia" ${audio.backend === "mymedia" ? "selected" : ""}>mymedia (planned)</option>
                <option value="plex" ${audio.backend === "plex" ? "selected" : ""}>plex (planned)</option>
                <option value="alexa_skill" ${audio.backend === "alexa_skill" ? "selected" : ""}>alexa_skill (planned)</option>
              </select>
            </div>
            <div class="field">
              <label>Echo Bluetooth MAC Address</label>
              <input type="text" id="bt-mac-input" name="mac_address" value="${esc(bt.mac_address || "")}" placeholder="AA:BB:CC:DD:EE:FF" />
            </div>
            <div class="field">
              <label>Device Friendly Name</label>
              <input type="text" id="bt-name-input" name="device_name" value="${esc(bt.device_name || "")}" placeholder="Echo Dot-XXX" />
            </div>
            <div class="field">
              <label>Sink Volume % (0–150, blank = unchanged)</label>
              <input type="number" name="sink_volume_percent" min="0" max="150" value="${esc(bt.sink_volume_percent ?? "")}" placeholder="Leave unchanged" />
            </div>
            <div class="field">
              <label>Connect Timeout (seconds)</label>
              <input type="number" name="connect_timeout_seconds" min="3" max="120" step="1" value="${esc(bt.connect_timeout_seconds ?? 15)}" />
            </div>
            <div class="field">
              <label>Connect Retries</label>
              <input type="number" name="connect_retries" min="1" max="10" value="${esc(bt.connect_retries ?? 2)}" />
            </div>
            <div class="field">
              <label>Sink Wait Timeout (seconds)</label>
              <input type="number" name="sink_wait_seconds" min="1" max="60" step="1" value="${esc(bt.sink_wait_seconds ?? 10)}" />
            </div>
            <div class="field">
              <label>Post-Connect Delay (seconds)</label>
              <input type="number" name="post_connect_delay_seconds" min="0" max="30" step="0.5" value="${esc(bt.post_connect_delay_seconds ?? 2.5)}" />
            </div>
            <div class="field">
              <label>Alexa Fallback Connect Command</label>
              <input type="text" name="alexa_connect_command" value="${esc(bt.alexa_connect_command ?? "connect bluetooth")}" />
            </div>
          </div>

          <div class="inline-row" style="margin-top:14px; gap:18px;">
            <label class="checkbox-row"><input type="checkbox" name="auto_connect" ${bt.auto_connect !== false ? "checked" : ""} /> Auto-connect Bluetooth before playback</label>
            <label class="checkbox-row"><input type="checkbox" name="disconnect_after" ${bt.disconnect_after !== false ? "checked" : ""} /> Disconnect Bluetooth after playback</label>
            <label class="checkbox-row"><input type="checkbox" name="restore_default_sink" ${bt.restore_default_sink !== false ? "checked" : ""} /> Restore host default speaker sink immediately</label>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save Bluetooth &amp; Audio Settings</button>
        </div>
      </form>
    `;
  }

  function renderHomeAssistantPanel() {
    const ha = settingsData.home_assistant || {};
    return `
      <form id="ha-settings-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Home Assistant &amp; Echo Dot Entities</h2>
              <div class="card-subtitle">Saved directly to <code>config.json → home_assistant</code>.</div>
            </div>
            <span class="badge ${ha.token_configured ? "badge-running" : "badge-failed"}">
              ${ha.token_from_env ? "Token via ENV ✓" : ha.token_configured ? `Token Set (${esc(ha.token_masked)})` : "Token Missing"}
            </span>
          </div>

          <div class="form-grid">
            <div class="field">
              <label>Home Assistant Base URL</label>
              <input type="url" name="url" value="${esc(ha.url || "http://localhost:8123")}" required />
            </div>
            <div class="field">
              <label>Token Environment Variable Name</label>
              <input type="text" name="token_env" value="${esc(ha.token_env || "HA_TOKEN")}" />
            </div>
            <div class="field">
              <label>Update Long-Lived Access Token (leave blank to keep current)</label>
              <input type="password" name="token" placeholder="Paste new token only to replace…" autocomplete="off" />
            </div>
            <div class="field">
              <label>Alexa Device ID (for chimes &amp; commands)</label>
              <input type="text" name="device_id" value="${esc(ha.device_id || "")}" />
            </div>
            <div class="field">
              <label>Notify Announce Entity</label>
              <input type="text" name="announce_entity" value="${esc(ha.announce_entity || "")}" />
            </div>
            <div class="field">
              <label>Notify Speak Entity</label>
              <input type="text" name="speak_entity" value="${esc(ha.speak_entity || "")}" />
            </div>
            <div class="field">
              <label>Media Player Entity</label>
              <input type="text" name="media_player_entity" value="${esc(ha.media_player_entity || "")}" />
            </div>
            <div class="field">
              <label>Default Echo Volume (0.0 – 1.0, blank = unchanged)</label>
              <input type="number" name="volume_level" min="0" max="1" step="0.05" value="${esc(ha.volume_level ?? "")}" placeholder="Leave unchanged" />
            </div>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save Home Assistant Settings</button>
        </div>
      </form>
    `;
  }

  function renderLogsAndHistoryPanel() {
    const svc = serviceInfo?.service || {};
    const sd = svc.systemd || {};
    const workers = serviceInfo?.workers || {};
    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Systemd Service Status (${esc(sd.unit || "vaani.service")})</h2>
            <div class="card-subtitle">Managed as a background user service with auto-start on boot.</div>
          </div>
          <span class="badge ${svc.state === "running" ? "badge-running" : "badge-warn"}">
            ${esc((svc.state || "running").toUpperCase())} • PID ${esc(svc.pid || "—")}
          </span>
        </div>
        <div class="preview-box">
          <strong>Systemd State:</strong> ${esc(sd.active_state || "standalone")} (${esc(sd.sub_state || "running")}) •
          <strong>Start on Boot:</strong> ${sd.enabled_on_boot ? "ENABLED ✓" : "manual"} •
          <strong>Uptime:</strong> ${esc(svc.uptime_label || "0s")}<br />
          <strong>Started (IST):</strong> ${esc(svc.started_at_ist || "—")} •
          <strong>Config Revision:</strong> #${svc.config_revision ?? 0}<br />
          <strong>In-Process Workers:</strong>
          News Scheduler = ${workers.news_scheduler?.enabled ? "ON" : "OFF"} •
          Alarm Scheduler = ${workers.alarm_scheduler?.enabled ? "ON" : "OFF"} •
          Audio Queue = ${workers.audio_queue?.is_paused ? "PAUSED" : workers.audio_queue?.is_playing ? "PLAYING" : "IDLE"}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Recent Playback History (SQLite)</h2>
            <div class="card-subtitle">Tracks played audio files, YouTube items, Kids Science News batches, and custom TTS messages.</div>
          </div>
          <div class="inline-row">
            <select id="history-filter" style="width:150px;">
              <option value="" ${historyFilter === "" ? "selected" : ""}>All Categories</option>
              <option value="youtube" ${historyFilter === "youtube" ? "selected" : ""}>YouTube</option>
              <option value="cached" ${historyFilter === "cached" ? "selected" : ""}>Cached MP3</option>
              <option value="local" ${historyFilter === "local" ? "selected" : ""}>Local File</option>
              <option value="news" ${historyFilter === "news" ? "selected" : ""}>Science News</option>
              <option value="tts" ${historyFilter === "tts" ? "selected" : ""}>Custom TTS</option>
              <option value="alexa" ${historyFilter === "alexa" ? "selected" : ""}>Alexa Control</option>
            </select>
            <button class="btn btn-secondary btn-sm" data-action="refresh-logs">↻ Refresh</button>
            <button class="btn btn-danger btn-sm" data-action="clear-history">Clear History</button>
          </div>
        </div>

        ${
          historyItems.length === 0
            ? `<div class="empty-state">No playback history recorded yet.</div>`
            : `
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Time (UTC)</th>
                      <th>Type</th>
                      <th>Title</th>
                      <th>Status</th>
                      <th>Details</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${historyItems
                      .map(
                        (h) => `
                        <tr>
                          <td class="mono">${esc((h.created_at || "").replace("T", " ").slice(0, 19))}</td>
                          <td><span class="badge badge-${esc(h.category)}">${esc(h.category)}</span></td>
                          <td>${esc(h.title)}</td>
                          <td><span class="badge badge-${esc(h.status)}">${esc(h.status)}</span></td>
                          <td style="color:var(--text-muted);">${esc(h.details || "")}</td>
                        </tr>
                      `
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>
            `
        }
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Service Log Tail</h2>
            <div class="card-subtitle mono">${esc(logData.path || "")}</div>
          </div>
          <div class="inline-row">
            <button class="btn btn-sm ${activeLogKey === "service" ? "btn-primary" : "btn-ghost"}" data-action="switch-log" data-log="service">vaani.log</button>
            <button class="btn btn-secondary btn-sm" data-action="refresh-logs">↻ Refresh</button>
          </div>
        </div>
        <div class="log-box">${esc((logData.lines || []).join("\n") || "(Log file is empty)")}</div>
      </div>
    `;
  }

  function render() {
    const bt = settingsData.audio?.bluetooth || {};
    const ha = settingsData.home_assistant || {};
    root.innerHTML = `
      <div class="view-header">
        <div>
          <h1>Local File Playback &amp; Global Settings</h1>
          <p>Browse or upload local audio files for Echo Dot playback, configure Bluetooth &amp; Home Assistant settings, and inspect logs.</p>
        </div>
      </div>

      <div class="stat-row">
        <div class="stat-tile">
          <div class="stat-label">Audio Target</div>
          <div class="stat-value">${esc(bt.device_name || "Not Set")}</div>
          <div class="stat-detail mono">${esc(bt.mac_address || "No MAC configured")}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Backend</div>
          <div class="stat-value">${esc(settingsData.audio?.backend || "bluetooth")}</div>
          <div class="stat-detail">Auto-connect: ${bt.auto_connect !== false ? "ON" : "OFF"} • Disconnect: ${bt.disconnect_after !== false ? "ON" : "OFF"}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Home Assistant</div>
          <div class="stat-value">${ha.token_configured ? "Connected" : "No Token"}</div>
          <div class="stat-detail mono">${esc(ha.url || "")}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Current Folder</div>
          <div class="stat-value">${browseData?.file_count ?? 0} audio files</div>
          <div class="stat-detail">${browseData?.dir_count ?? 0} subfolder(s)</div>
        </div>
      </div>

      <div class="subtabs">
        <button class="subtab ${activeSubtab === "files" ? "active" : ""}" data-subtab="files">♫ Local Files &amp; Upload</button>
        <button class="subtab ${activeSubtab === "bluetooth" ? "active" : ""}" data-subtab="bluetooth">📡 Bluetooth &amp; Audio</button>
        <button class="subtab ${activeSubtab === "ha" ? "active" : ""}" data-subtab="ha">🏠 Home Assistant</button>
        <button class="subtab ${activeSubtab === "logs" ? "active" : ""}" data-subtab="logs">📜 Service, History &amp; Logs</button>
      </div>

      <div class="stack">
        ${
          activeSubtab === "files"
            ? renderFilesPanel()
            : activeSubtab === "bluetooth"
              ? renderBluetoothPanel()
              : activeSubtab === "ha"
                ? renderHomeAssistantPanel()
                : renderLogsAndHistoryPanel()
        }
      </div>
    `;
    bindEvents();
  }

  function bindEvents() {
    root.querySelectorAll("[data-subtab]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        activeSubtab = btn.dataset.subtab;
        if (activeSubtab === "logs") {
          await loadLogsAndHistory();
        }
        render();
      });
    });

    root.querySelector("#history-filter")?.addEventListener("change", async (ev) => {
      historyFilter = ev.target.value;
      await loadLogsAndHistory();
      render();
    });

    root.querySelector("#browse-tag-filter")?.addEventListener("change", async (ev) => {
      fileTagFilter = ev.target.value || "";
      await loadBrowse(currentPath);
      render();
    });

    root.querySelectorAll("[data-action]").forEach((el) => {
      el.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        const action = el.dataset.action;
        try {
          if (action === "goto-dir") {
            fileQuery = "";
            await loadBrowse(el.dataset.path);
            render();
          } else if (action === "goto-parent" && browseData?.parent_path) {
            fileQuery = "";
            await loadBrowse(browseData.parent_path);
            render();
          } else if (action === "browse-go") {
            const p = root.querySelector("#browse-path-input")?.value.trim();
            fileQuery = root.querySelector("#browse-filter-input")?.value.trim() || "";
            fileTagFilter = root.querySelector("#browse-tag-filter")?.value || "";
            await loadBrowse(p);
            render();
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
          } else if (action === "probe-durations") {
            el.disabled = true;
            await loadBrowse(currentPath, true);
            toast("Probed audio durations", "success");
            render();
          } else if (action === "bookmark-current") {
            const label = prompt("Bookmark label for this folder:", currentPath.split("/").pop() || "Folder");
            if (!label) return;
            await api("/api/local/dirs", {
              method: "POST",
              body: { label, path: currentPath },
            });
            toast(`Bookmarked '${label}'`, "success");
            await loadAll();
          } else if (action === "del-bookmark") {
            await api(`/api/local/dirs/${el.dataset.id}`, { method: "DELETE" });
            toast("Removed folder bookmark", "info");
            await loadAll();
          } else if (action === "file-play" || action === "play-direct") {
            const filePath =
              action === "play-direct"
                ? root.querySelector("#direct-file-path")?.value.trim()
                : el.dataset.path;
            if (!filePath) return toast("Enter or select an audio file path", "error");
            const mode = el.dataset.mode;
            const res = await api("/api/local/play", {
              method: "POST",
              body: { file_path: filePath, mode, ...getPlaybackOverrides() },
            });
            if (mode === "dry_run") {
              dryRunPlan = res.plan;
              toast("Dry-run plan ready", "success");
              render();
            } else {
              toast(
                mode === "play_now" ? "Started local audio playback" : "Added local file to queue",
                "success"
              );
              await refreshGlobalStatus();
            }
          } else if (action === "close-plan") {
            dryRunPlan = null;
            render();
          } else if (action === "upload-file") {
            const input = root.querySelector("#upload-audio-input");
            const file = input?.files?.[0];
            if (!file) return toast("Choose an audio file to upload first", "error");
            el.disabled = true;
            const fd = new FormData();
            fd.append("file", file);
            const upTags = root.querySelector("#upload-audio-tags")?.value.trim() || "";
            if (upTags) fd.append("tags", upTags);
            const up = await api("/api/local/upload", { method: "POST", body: fd });
            toast(`Uploaded '${up.file.name}' (${up.file.size_label})`, "success");
            if (el.dataset.play === "true") {
              await api("/api/local/play", {
                method: "POST",
                body: {
                  file_path: up.file.path,
                  mode: "play_now",
                  ...getPlaybackOverrides(),
                },
              });
              toast(`Playing '${up.file.name}'`, "success");
              await refreshGlobalStatus();
            }
            currentPath = browseData?.uploads_dir || currentPath;
            await loadAll();
          } else if (action === "delete-upload") {
            if (!confirm("Delete this uploaded audio file?")) return;
            await api(
              `/api/local/upload?file_path=${encodeURIComponent(el.dataset.path)}`,
              { method: "DELETE" }
            );
            toast("Deleted uploaded audio file", "info");
            await loadBrowse(currentPath);
            render();
            await refreshGlobalStatus();
          } else if (action === "scan-bt") {
            el.disabled = true;
            btScanResult = await api("/api/bluetooth/devices");
            toast(
              btScanResult.ok
                ? `Found ${btScanResult.devices.length} paired device(s)`
                : btScanResult.error,
              btScanResult.ok ? "success" : "error"
            );
            render();
          } else if (action === "pick-bt-device") {
            const macInput = root.querySelector("#bt-mac-input");
            const nameInput = root.querySelector("#bt-name-input");
            if (macInput) macInput.value = el.dataset.mac;
            if (nameInput) nameInput.value = el.dataset.name;
            toast(`Selected ${el.dataset.name} — click Save to persist`, "info");
          } else if (action === "switch-log") {
            activeLogKey = el.dataset.log;
            await loadLogsAndHistory();
            render();
          } else if (action === "refresh-logs") {
            await loadLogsAndHistory();
            render();
          } else if (action === "clear-history") {
            if (!confirm("Clear all recorded playback history?")) return;
            await api("/api/history", { method: "DELETE" });
            toast("Playback history cleared", "info");
            await loadLogsAndHistory();
            render();
          }
        } catch (err) {
          toast(err.message, "error");
        } finally {
          el.disabled = false;
        }
      });
    });

    // Save Bluetooth & Audio Settings
    root.querySelector("#bt-settings-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const sinkVolRaw = String(fd.get("sink_volume_percent") || "").trim();
      const payload = {
        backend: String(fd.get("backend") || "bluetooth"),
        bluetooth: {
          mac_address: String(fd.get("mac_address") || "").trim(),
          device_name: String(fd.get("device_name") || "").trim(),
          sink_volume_percent: sinkVolRaw ? Number(sinkVolRaw) : null,
          clear_sink_volume: !sinkVolRaw,
          connect_timeout_seconds: Number(fd.get("connect_timeout_seconds") || 15),
          connect_retries: Number(fd.get("connect_retries") || 2),
          sink_wait_seconds: Number(fd.get("sink_wait_seconds") || 10),
          post_connect_delay_seconds: Number(fd.get("post_connect_delay_seconds") || 2.5),
          alexa_connect_command: String(fd.get("alexa_connect_command") || "").trim(),
          auto_connect: fd.get("auto_connect") === "on",
          disconnect_after: fd.get("disconnect_after") === "on",
          restore_default_sink: fd.get("restore_default_sink") === "on",
        },
      };
      try {
        await api("/api/local/settings", { method: "PUT", body: payload });
        toast("Bluetooth & audio settings saved to config.json", "success");
        await loadAll();
        await refreshGlobalStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Save Home Assistant Settings
    root.querySelector("#ha-settings-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const volRaw = String(fd.get("volume_level") || "").trim();
      const tokenRaw = String(fd.get("token") || "").trim();
      const payload = {
        home_assistant: {
          url: String(fd.get("url") || "").trim(),
          token_env: String(fd.get("token_env") || "HA_TOKEN").trim(),
          token: tokenRaw || null,
          device_id: String(fd.get("device_id") || "").trim(),
          announce_entity: String(fd.get("announce_entity") || "").trim(),
          speak_entity: String(fd.get("speak_entity") || "").trim(),
          media_player_entity: String(fd.get("media_player_entity") || "").trim(),
          volume_level: volRaw ? Number(volRaw) : null,
          clear_volume_level: !volRaw,
        },
      };
      try {
        await api("/api/local/settings", { method: "PUT", body: payload });
        toast("Home Assistant settings saved to config.json", "success");
        await loadAll();
        await refreshGlobalStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  await loadAll();
  return { refresh: loadAll };
}
