/**
 * View 4: Alexa Echo Control — Text Commands, Smart Switches,
 * Weather Announcements, Alarms/Timers/Reminders, Volume & Control Settings.
 */

import { api, esc, toast } from "../api.js";

const COMMON_ALEXA_CHIMES = [
  "amzn_sfx_doorbell_chime_01",
  "amzn_sfx_doorbell_chime_02",
  "amzn_sfx_bell_short_chime_01",
  "amzn_sfx_bell_short_chime_02",
  "amzn_sfx_electronic_beep_01",
  "amzn_sfx_trumpet_bugle_04",
];

export async function mountAlexaView(root, { refreshGlobalStatus }) {
  let activeSubtab = "controls"; // 'controls' | 'alarms' | 'settings'
  let overview = null;
  let alarmsData = { alarms: [], scheduler: {}, examples: [], cached_tracks: [] };
  let lastPreview = "";
  let editingPresetId = null;
  let editingAlarmId = null;
  let alarmDraft = null;
  let alarmJsonText = "";

  async function loadAll() {
    const [ov, al] = await Promise.all([
      api("/api/alexa/overview"),
      api("/api/alexa/alarms"),
    ]);
    overview = ov;
    alarmsData = al;
    if (!alarmJsonText && (al.examples || []).length > 0) {
      alarmJsonText = JSON.stringify(
        {
          alarms: al.examples.map(({ id, ...rest }) => rest),
        },
        null,
        2
      );
    }
    render();
  }

  function isDestructive(commandText) {
    const low = String(commandText || "").toLowerCase();
    return low.includes("cancel all") || low.includes("delete all");
  }

  function renderControlsPanel() {
    const presets = overview.presets || [];
    const dev = overview.device || {};
    const settings = overview.settings || {};
    const history = overview.history || [];

    const switches = presets.filter((p) => p.category === "switch");
    const weatherPresets = presets.filter((p) => p.category === "weather");
    const otherPresets = presets.filter(
      (p) => !["switch", "weather", "alarm"].includes(p.category)
    );

    const recentUniqueCmds = [];
    const seen = new Set();
    for (const h of history) {
      const cmd = (h.source || "").trim();
      if (cmd && !cmd.startsWith("media_player.") && !cmd.startsWith("amzn_sfx_") && !seen.has(cmd.toLowerCase())) {
        seen.add(cmd.toLowerCase());
        recentUniqueCmds.push(cmd);
        if (recentUniqueCmds.length >= 6) break;
      }
    }

    const volPercent =
      dev.volume_level !== null && dev.volume_level !== undefined
        ? Math.round(Number(dev.volume_level) * 100)
        : 50;

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Send Text Command to Alexa Echo</h2>
            <div class="card-subtitle">Type anything you would normally say to Alexa (uses <code>alexa_devices.send_text_command</code>).</div>
          </div>
          <button class="btn btn-danger btn-sm" data-action="quick-cmd" data-cmd="stop">⏹ Stop Alexa</button>
        </div>

        <form id="alexa-cmd-form" class="stack" style="gap:10px;">
          <div class="inline-row">
            <input type="text" id="alexa-cmd-input" class="inline-grow" placeholder="e.g. turn off living room light, announce weather, set alarm for 7 AM, play rain sounds…" required />
            <button type="submit" class="btn btn-primary btn-sm">▶ Send to Alexa</button>
            <button type="button" class="btn btn-ghost btn-sm" data-action="cmd-dry-run">👁 Preview</button>
          </div>
        </form>

        ${
          lastPreview
            ? `<div class="preview-box" style="margin-top:10px;"><strong>Dry-Run Preview:</strong> ${esc(lastPreview)}</div>`
            : ""
        }

        ${
          recentUniqueCmds.length > 0
            ? `
              <div style="margin-top:12px;">
                <div class="field-hint" style="margin-bottom:6px;">Recent Commands (click to re-run):</div>
                <div class="chip-list">
                  ${recentUniqueCmds
                    .map(
                      (c) =>
                        `<span class="chip" style="cursor:pointer;" data-action="quick-cmd" data-cmd="${esc(c)}">↻ ${esc(c)}</span>`
                    )
                    .join("")}
                </div>
              </div>
            `
            : ""
        }
      </div>

      <div class="grid-2">
        <!-- Smart Home Switches -->
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Smart Switches (${switches.length})</h2>
              <div class="card-subtitle">Quick ON / OFF controls (manage devices in Control Settings).</div>
            </div>
            <button class="btn btn-ghost btn-xs" data-action="goto-settings">+ Add Switch</button>
          </div>
          ${
            switches.length === 0
              ? `<div class="empty-state">No switches configured. Add smart switches in Control Settings.</div>`
              : `
                <div class="item-list">
                  ${switches
                    .map(
                      (sw) => `
                      <div class="list-row">
                        <div class="list-main">
                          <div class="list-title">${esc(sw.icon || "💡")} ${esc(sw.name)}</div>
                          <div class="list-meta mono">${esc(sw.command_text)}${sw.off_command_text ? ` / ${esc(sw.off_command_text)}` : ""}</div>
                        </div>
                        <div class="list-actions">
                          <button class="btn btn-success btn-sm" data-action="preset-trigger" data-id="${sw.id}" data-act="on">ON</button>
                          ${
                            sw.off_command_text
                              ? `<button class="btn btn-danger btn-sm" data-action="preset-trigger" data-id="${sw.id}" data-act="off">OFF</button>`
                              : ""
                          }
                        </div>
                      </div>
                    `
                    )
                    .join("")}
                </div>
              `
          }
        </div>

        <!-- Weather & Info -->
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Weather &amp; Info</h2>
              <div class="card-subtitle">Ask Alexa to announce current weather or forecasts on Echo.</div>
            </div>
          </div>
          <div class="inline-row" style="margin-bottom:12px;">
            <input type="text" id="weather-loc-input" class="inline-grow" placeholder="Location (optional, blank = Echo default)" value="${esc(settings.alexa_default_weather_location || "")}" />
          </div>
          <div class="inline-row" style="margin-bottom:14px;">
            <button class="btn btn-primary btn-sm" data-action="weather" data-mode="current">🌤 Current Weather</button>
            <button class="btn btn-secondary btn-sm" data-action="weather" data-mode="today">☀ Today</button>
            <button class="btn btn-secondary btn-sm" data-action="weather" data-mode="tomorrow">🌦 Tomorrow</button>
            <button class="btn btn-secondary btn-sm" data-action="weather" data-mode="weekend">📅 Weekend</button>
          </div>
          ${
            weatherPresets.length > 0
              ? `
                <div class="field-hint" style="margin-bottom:6px;">Saved Weather / Info Shortcuts:</div>
                <div class="inline-row">
                  ${weatherPresets
                    .map(
                      (p) =>
                        `<button class="btn btn-ghost btn-sm" data-action="preset-trigger" data-id="${p.id}" data-act="run">${esc(p.icon || "🌤")} ${esc(p.name)}</button>`
                    )
                    .join("")}
                </div>
              `
              : ""
          }
        </div>
      </div>

      <div class="grid-2">
        <!-- Volume & Chime -->
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Echo Volume &amp; Sound</h2>
              <div class="card-subtitle mono">${esc(dev.media_player_entity || "media_player_entity not set")}</div>
            </div>
            <span class="badge badge-pending" id="alexa-vol-badge">${volPercent}%</span>
          </div>
          <div class="stack" style="gap:12px;">
            <div class="inline-row">
              <input type="range" id="alexa-vol-slider" min="0" max="100" step="5" value="${volPercent}" style="flex:1;" />
              <button class="btn btn-primary btn-sm" data-action="apply-volume">Set Volume</button>
            </div>
            <div class="inline-row">
              ${[0, 20, 40, 60, 80, 100]
                .map(
                  (pct) =>
                    `<button class="btn btn-ghost btn-xs" data-action="quick-vol" data-pct="${pct}">${pct === 0 ? "Mute (0%)" : `${pct}%`}</button>`
                )
                .join("")}
              <span style="flex:1"></span>
              <button class="btn btn-secondary btn-xs" data-action="test-chime">🔔 Test Chime</button>
            </div>
          </div>
        </div>

        <!-- Routines & Custom Shortcuts -->
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Routines &amp; Quick Commands (${otherPresets.length})</h2>
              <div class="card-subtitle">One-tap custom Alexa commands and routines.</div>
            </div>
            <button class="btn btn-ghost btn-xs" data-action="goto-settings">+ Add Shortcut</button>
          </div>
          ${
            otherPresets.length === 0
              ? `<div class="empty-state">No routine shortcuts yet. Add some in Control Settings.</div>`
              : `
                <div class="inline-row" style="gap:8px;">
                  ${otherPresets
                    .map(
                      (p) =>
                        `<button class="btn btn-secondary btn-sm" data-action="preset-trigger" data-id="${p.id}" data-act="run" title="${esc(p.command_text)}">${esc(p.icon || "⚡")} ${esc(p.name)}</button>`
                    )
                    .join("")}
                </div>
              `
          }
        </div>
      </div>
    `;
  }

  function renderAlarmsPanel() {
    const alarmPresets = (overview.presets || []).filter((p) => p.category === "alarm");
    const sched = alarmsData.scheduler || {};
    const alarms = alarmsData.alarms || [];
    const examples = alarmsData.examples || [];
    const cachedTracks = alarmsData.cached_tracks || [];

    const editingAlarm =
      alarms.find((a) => a.id === editingAlarmId) || alarmDraft || null;
    const recVal = editingAlarm?.recurrence || "daily";
    const customDays = new Set(
      String(editingAlarm?.days_of_week || "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
    );
    const dayLabels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

    return `
      <!-- Background Scheduled Notification Alarms & Configurable Reminders -->
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">🔔 Background Notification Alarms &amp; Reminders (${alarms.length})</h2>
            <div class="card-subtitle">
              Runs automatically in the background (IST). Speaks custom notifications, rings chimes, runs Alexa commands (e.g. <code>turn on living room light</code>), plays background music, or syncs directly to native Alexa Reminders.
            </div>
          </div>
          <div class="inline-row">
            <span class="badge ${sched.enabled ? "badge-running" : "badge-stopped"}">
              Scheduler: ${sched.enabled ? "ACTIVE" : "PAUSED"}
            </span>
            <button type="button" class="btn btn-sm ${sched.enabled ? "btn-danger" : "btn-success"}" data-action="alarm-sched-toggle" data-next="${!sched.enabled}">
              ${sched.enabled ? "⏸ Pause Scheduler" : "▶ Resume Scheduler"}
            </button>
          </div>
        </div>

        <div class="preview-box" style="margin-bottom:14px;">
          <strong>IST Clock:</strong> ${esc(sched.current_time_ist || "—")} •
          <strong>Active Alarms:</strong> ${sched.enabled_count ?? 0} / ${sched.total_count ?? 0} •
          <strong>Next Scheduled:</strong> ${
            sched.next_alarm
              ? `${esc(sched.next_alarm.name)} at ${esc(sched.next_alarm.next_run_ist)} (in ${sched.next_alarm.in_minutes}m)`
              : "None enabled"
          }
        </div>

        <!-- Configurable Example Templates -->
        <div style="margin-bottom:14px; padding:10px 12px; background:var(--bg-elev); border:1px solid var(--border); border-radius:6px;">
          <div class="field-hint" style="margin-bottom:8px;">
            <strong>Quick Configurable Examples:</strong> click an example to pre-fill the form below, tweak any field, and save (or import/export JSON):
          </div>
          <div class="inline-row">
            ${examples
              .map(
                (ex, idx) =>
                  `<button type="button" class="btn btn-secondary btn-xs" data-action="load-alarm-example" data-idx="${idx}">✨ ${esc(ex.name)} (${esc(ex.time_hm)})</button>`
              )
              .join("")}
            <button type="button" class="btn btn-ghost btn-xs" data-action="export-alarms-json">⬇ Export Current to JSON</button>
          </div>

          <details class="collapsible" style="margin-top:8px;">
            <summary>Configure via JSON Example (matches <code>examples/alexa_alarms_example.json</code>)</summary>
            <div class="stack" style="gap:8px; margin-top:8px;">
              <textarea id="alarm-json-editor" class="mono" style="min-height:170px;">${esc(alarmJsonText)}</textarea>
              <div class="inline-row">
                <button type="button" class="btn btn-primary btn-xs" data-action="import-alarms-json" data-replace="false">+ Import &amp; Append JSON</button>
                <button type="button" class="btn btn-danger btn-xs" data-action="import-alarms-json" data-replace="true">↻ Replace All from JSON</button>
              </div>
            </div>
          </details>
        </div>

        <!-- Create / Edit Notification Alarm Form -->
        <form id="sched-alarm-form" class="stack" style="gap:12px; padding-bottom:16px; border-bottom:1px solid var(--border);">
          <div class="form-grid">
            <div class="field">
              <label>Alarm / Reminder Name</label>
              <input type="text" name="name" value="${esc(editingAlarm?.name || "")}" placeholder="e.g. Morning Wake-Up & Living Room Light ON" required />
            </div>
            <div class="field">
              <label>Time (IST, 24h HH:MM)</label>
              <input type="time" name="time_hm" value="${esc(editingAlarm?.time_hm || "07:00")}" required />
            </div>
            <div class="field">
              <label>Repeat Schedule</label>
              <select name="recurrence" id="sched-alarm-rec">
                <option value="daily" ${recVal === "daily" ? "selected" : ""}>Every Day</option>
                <option value="weekdays" ${recVal === "weekdays" ? "selected" : ""}>Weekdays (Mon–Fri)</option>
                <option value="weekends" ${recVal === "weekends" ? "selected" : ""}>Weekends (Sat–Sun)</option>
                <option value="once" ${recVal === "once" ? "selected" : ""}>Once (auto-disables after firing)</option>
                <option value="custom" ${recVal === "custom" ? "selected" : ""}>Custom Days</option>
              </select>
            </div>
            <div class="field">
              <label>Notification Style</label>
              <select name="notify_mode">
                <option value="speak" ${(editingAlarm?.notify_mode || "speak") === "speak" ? "selected" : ""}>Speak (TTS via speak_entity)</option>
                <option value="announce" ${editingAlarm?.notify_mode === "announce" ? "selected" : ""}>Announce (Alexa chime + announce_entity)</option>
                <option value="none" ${editingAlarm?.notify_mode === "none" ? "selected" : ""}>No Spoken Notification (chime/command/audio only)</option>
              </select>
            </div>
          </div>

          <div id="custom-days-wrap" style="display:${recVal === "custom" ? "block" : "none"};">
            <div class="field-hint" style="margin-bottom:6px;">Select Days of Week:</div>
            <div class="inline-row" style="gap:12px;">
              ${dayLabels
                .map(
                  (lbl, i) => `
                  <label class="checkbox-row">
                    <input type="checkbox" class="custom-day-cb" value="${i}" ${customDays.has(String(i)) ? "checked" : ""} />
                    <span>${lbl}</span>
                  </label>
                `
                )
                .join("")}
            </div>
          </div>

          <div class="field">
            <label>Spoken Notification / Reminder Message (supports <code>{time}</code> and <code>{name}</code>)</label>
            <textarea name="notification_message" placeholder="Good morning! It is {time}. Time to wake up!">${esc(editingAlarm?.notification_message || "")}</textarea>
          </div>

          <div class="form-grid">
            <div class="field">
              <label>Chimes Before</label>
              <input type="number" name="chimes_before" min="0" max="5" value="${esc(editingAlarm?.chimes_before ?? 1)}" />
            </div>
            <div class="field">
              <label>Chimes After</label>
              <input type="number" name="chimes_after" min="0" max="5" value="${esc(editingAlarm?.chimes_after ?? 0)}" />
            </div>
            <div class="field">
              <label>Chime Sound (blank = default)</label>
              <input type="text" name="chime_sound" list="alexa-ctrl-chime-list" value="${esc(editingAlarm?.chime_sound || "")}" placeholder="Default chime" />
            </div>
            <div class="field">
              <label>Echo Volume (0.0–1.0, blank = unchanged)</label>
              <input type="number" name="volume_level" min="0" max="1" step="0.05" value="${esc(editingAlarm?.volume_level ?? "")}" placeholder="Unchanged" />
            </div>
          </div>

          <div class="form-grid">
            <div class="field">
              <label>Optional Follow-up Alexa Command</label>
              <input type="text" name="alexa_command" value="${esc(editingAlarm?.alexa_command || "")}" placeholder="e.g. turn on living room light, what is the weather today" />
            </div>
            <div class="field">
              <label>Optional Background Audio (Local path, Cached MP3, or YouTube URL)</label>
              <input type="text" id="sched-audio-input" name="audio_source" value="${esc(editingAlarm?.audio_source || "")}" placeholder="Leave blank or pick from cached MP3s →" />
            </div>
            ${
              cachedTracks.length > 0
                ? `
                  <div class="field">
                    <label>Pick Cached MP3 for Alarm Audio</label>
                    <select id="sched-audio-picker">
                      <option value="">(Select cached MP3…)</option>
                      ${cachedTracks
                        .map(
                          (t) =>
                            `<option value="${esc(t.path)}">[${esc(t.uploader)}] ${esc(t.title)}</option>`
                        )
                        .join("")}
                    </select>
                  </div>
                `
                : ""
            }
          </div>

          <div class="inline-row" style="gap:16px;">
            <label class="checkbox-row">
              <input type="checkbox" name="enabled" ${editingAlarm ? (editingAlarm.enabled !== false ? "checked" : "") : "checked"} />
              <span>Enabled in background scheduler</span>
            </label>
            <label class="checkbox-row">
              <input type="checkbox" name="also_sync_alexa" />
              <span>Also send native Alexa Reminder (<code>remind me ...</code>) on save</span>
            </label>
          </div>

          <div class="inline-row">
            <button type="submit" class="btn btn-primary btn-sm">
              ${editingAlarmId ? "💾 Update Scheduled Alarm" : "+ Save Background Notification Alarm"}
            </button>
            ${
              editingAlarmId || alarmDraft
                ? `<button type="button" class="btn btn-ghost btn-sm" data-action="alarm-cancel-edit">Cancel</button>`
                : ""
            }
          </div>
        </form>

        <!-- Configured Alarms & Reminders List -->
        <div style="margin-top:16px;">
          ${
            lastPreview
              ? `<div class="preview-box" style="margin-bottom:12px;"><strong>Preview:</strong><br />${esc(lastPreview)}</div>`
              : ""
          }
          ${
            alarms.length === 0
              ? `<div class="empty-state">No background notification alarms configured yet. Click any Quick Example above to get started!</div>`
              : `
                <div class="item-list">
                  ${alarms
                    .map((a) => {
                      const tags = [];
                      if (a.chimes_before > 0) tags.push(`Chime ×${a.chimes_before}`);
                      if (a.notify_mode !== "none" && a.notification_message) {
                        tags.push(`${a.notify_mode.toUpperCase()}: "${a.notification_message.slice(0, 70)}${a.notification_message.length > 70 ? "…" : ""}"`);
                      }
                      if (a.alexa_command) tags.push(`Cmd: "${a.alexa_command}"`);
                      if (a.audio_source) tags.push(`Audio: ${a.audio_source.split("/").pop()}`);
                      return `
                        <div class="list-row ${a.enabled ? "is-playing" : ""}">
                          <div class="list-main">
                            <div class="list-title">
                              <span class="mono" style="margin-right:8px; color:var(--accent-hover);">${esc(a.time_hm)}</span>
                              ${esc(a.name)}
                              <span class="badge ${a.enabled ? "badge-running" : "badge-stopped"}" style="margin-left:6px;">${a.enabled ? "ON" : "OFF"}</span>
                              <span class="badge badge-pending" style="margin-left:4px;">${esc(a.recurrence)}</span>
                            </div>
                            <div class="list-meta">
                              ${tags.map((t) => `<span>${esc(t)}</span>`).join("<span>•</span>")}
                            </div>
                            <div class="list-meta">
                              ${a.next_run_ist ? `<span>Next: ${esc(a.next_run_ist)}</span>` : "<span>Paused</span>"}
                              ${a.last_status ? `<span>Last: ${esc(a.last_status)}</span>` : ""}
                            </div>
                          </div>
                          <div class="list-actions">
                            <button type="button" class="btn btn-sm ${a.enabled ? "btn-ghost" : "btn-success"}" data-action="sched-alarm-toggle" data-id="${a.id}" data-next="${!a.enabled}">
                              ${a.enabled ? "Disable" : "Enable"}
                            </button>
                            <button type="button" class="btn btn-primary btn-xs" data-action="sched-alarm-trigger" data-id="${a.id}" data-dry="false" title="Play notification alarm in background right now">▶ Play BG</button>
                            <button type="button" class="btn btn-secondary btn-xs" data-action="sched-alarm-sync" data-id="${a.id}" title="Also create native Alexa Reminder on Echo">🔔 Sync Alexa</button>
                            <button type="button" class="btn btn-ghost btn-xs" data-action="sched-alarm-trigger" data-id="${a.id}" data-dry="true" title="Dry-run preview">👁</button>
                            <button type="button" class="btn btn-ghost btn-xs" data-action="sched-alarm-edit" data-id="${a.id}">✎</button>
                            <button type="button" class="btn btn-danger btn-xs" data-action="sched-alarm-delete" data-id="${a.id}">✕</button>
                          </div>
                        </div>
                      `;
                    })
                    .join("")}
                </div>
              `
          }
        </div>
      </div>

      <!-- Quick One-Off Native Alexa Alarms, Timers & Reminders -->
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">⏰ Quick Native Alexa Alarm</h2>
              <div class="card-subtitle">Sends native <code>set an alarm</code> directly to Echo Dot.</div>
            </div>
          </div>
          <form id="alexa-alarm-form" class="stack" style="gap:12px;">
            <div class="form-grid">
              <div class="field">
                <label>Time</label>
                <input type="time" name="time" value="07:00" required />
              </div>
              <div class="field">
                <label>Repeat</label>
                <select name="recurrence">
                  <option value="once">Once</option>
                  <option value="every day">Every day</option>
                  <option value="weekdays">Weekdays (Mon–Fri)</option>
                  <option value="weekends">Weekends (Sat–Sun)</option>
                </select>
              </div>
            </div>
            <div class="field">
              <label>Alarm Label (optional)</label>
              <input type="text" name="label" placeholder="e.g. school, wake up, study" />
            </div>
            <div class="inline-row">
              <button type="submit" class="btn btn-primary btn-sm">⏰ Set Native Alarm</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="alarm-preview">👁 Preview</button>
            </div>
          </form>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">⏳ Quick Countdown Timer</h2>
              <div class="card-subtitle">Start a quick timer or custom duration on Echo Dot.</div>
            </div>
          </div>
          <div class="inline-row" style="margin-bottom:12px;">
            ${[5, 10, 15, 20, 30, 45]
              .map(
                (m) =>
                  `<button class="btn btn-secondary btn-sm" data-action="quick-timer" data-mins="${m}">⏱ ${m} min</button>`
              )
              .join("")}
          </div>
          <form id="alexa-timer-form" class="stack" style="gap:12px;">
            <div class="form-grid">
              <div class="field">
                <label>Minutes</label>
                <input type="number" name="duration_minutes" min="0" max="1440" value="10" />
              </div>
              <div class="field">
                <label>Seconds</label>
                <input type="number" name="duration_seconds" min="0" max="59" value="0" />
              </div>
            </div>
            <div class="field">
              <label>Timer Label (optional)</label>
              <input type="text" name="label" placeholder="e.g. homework, cooking, tea" />
            </div>
            <div class="inline-row">
              <button type="submit" class="btn btn-primary btn-sm">⏳ Start Timer</button>
            </div>
          </form>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">📝 Quick One-Off Alexa Reminder</h2>
              <div class="card-subtitle">Sends native <code>remind me</code> immediately to Echo Dot.</div>
            </div>
          </div>
          <form id="alexa-reminder-form" class="stack" style="gap:12px;">
            <div class="field">
              <label>What should Alexa remind you?</label>
              <input type="text" name="label" placeholder="e.g. take medicine, switch off geyser" required />
            </div>
            <div class="form-grid">
              <div class="field">
                <label>At Time (optional)</label>
                <input type="time" name="time" />
              </div>
              <div class="field">
                <label>Or In Minutes (if time blank)</label>
                <input type="number" name="duration_minutes" min="1" max="1440" placeholder="e.g. 15" />
              </div>
            </div>
            <div>
              <button type="submit" class="btn btn-primary btn-sm">📝 Set Native Reminder</button>
            </div>
          </form>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Manage Active Echo Alarms &amp; Timers</h2>
              <div class="card-subtitle">Query or cancel alarms &amp; timers on Echo Dot.</div>
            </div>
          </div>
          <div class="inline-row">
            ${alarmPresets
              .map(
                (p) =>
                  `<button class="btn ${isDestructive(p.command_text) ? "btn-danger" : "btn-secondary"} btn-sm" data-action="preset-trigger" data-id="${p.id}" data-act="run">${esc(p.icon || "⏰")} ${esc(p.name)}</button>`
              )
              .join("")}
            <button class="btn btn-secondary btn-sm" data-action="quick-cmd" data-cmd="what are my reminders">📝 List Reminders</button>
            <button class="btn btn-secondary btn-sm" data-action="quick-cmd" data-cmd="how much time is left on my timer">⏳ Check Timers</button>
            <button class="btn btn-danger btn-sm" data-action="quick-cmd" data-cmd="cancel all timers">✕ Cancel All Timers</button>
          </div>
        </div>
      </div>
    `;
  }

  function renderSettingsPanel() {
    const dev = overview.device || {};
    const settings = overview.settings || {};
    const presets = overview.presets || [];
    const history = overview.history || [];
    const editing = presets.find((p) => p.id === editingPresetId) || null;

    return `
      <!-- Manage Switches & Quick Command Presets -->
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">${editing ? `Edit Preset: ${esc(editing.name)}` : "Add Smart Switch or Command Preset"}</h2>
            <div class="card-subtitle">Switches show ON/OFF buttons (e.g. Living Room Light, Bedroom Lamp). Other categories show one-tap command buttons.</div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" data-action="presets-reset">↺ Restore Defaults</button>
        </div>

        <form id="alexa-preset-form" class="stack" style="gap:12px;">
          <div class="form-grid">
            <div class="field">
              <label>Display Name</label>
              <input type="text" name="name" value="${esc(editing?.name || "")}" placeholder="e.g. Living Room Light, Bedroom Fan, Morning News" required />
            </div>
            <div class="field">
              <label>Category</label>
              <select name="category">
                ${["switch", "weather", "alarm", "routine", "media", "custom"]
                  .map(
                    (c) =>
                      `<option value="${c}" ${(editing?.category || "switch") === c ? "selected" : ""}>${c}</option>`
                  )
                  .join("")}
              </select>
            </div>
            <div class="field">
              <label>Icon (emoji)</label>
              <input type="text" name="icon" value="${esc(editing?.icon || "💡")}" maxlength="12" />
            </div>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Primary / ON Alexa Command</label>
              <input type="text" name="command_text" value="${esc(editing?.command_text || "")}" placeholder="e.g. turn on living room light" required />
            </div>
            <div class="field">
              <label>OFF Alexa Command (for switches only, optional)</label>
              <input type="text" name="off_command_text" value="${esc(editing?.off_command_text || "")}" placeholder="e.g. turn off living room light" />
            </div>
          </div>
          <div class="inline-row">
            <button type="submit" class="btn btn-primary btn-sm">${editing ? "💾 Update Preset" : "+ Add Preset"}</button>
            ${
              editing
                ? `<button type="button" class="btn btn-ghost btn-sm" data-action="preset-cancel-edit">Cancel Edit</button>`
                : ""
            }
          </div>
        </form>

        <div class="table-wrap" style="margin-top:16px;">
          <table>
            <thead>
              <tr>
                <th>Preset</th>
                <th>Category</th>
                <th>Command (ON / Run)</th>
                <th>OFF Command</th>
                <th style="text-align:right;">Actions</th>
              </tr>
            </thead>
            <tbody>
              ${presets
                .map(
                  (p) => `
                  <tr>
                    <td><strong>${esc(p.icon || "⚡")} ${esc(p.name)}</strong></td>
                    <td><span class="badge badge-pending">${esc(p.category)}</span></td>
                    <td class="mono">${esc(p.command_text)}</td>
                    <td class="mono" style="color:var(--text-muted);">${esc(p.off_command_text || "—")}</td>
                    <td style="text-align:right;">
                      <div class="inline-row" style="justify-content:flex-end;">
                        <button type="button" class="btn btn-ghost btn-xs" data-action="preset-edit" data-id="${p.id}">✎ Edit</button>
                        <button type="button" class="btn btn-danger btn-xs" data-action="preset-delete" data-id="${p.id}">✕</button>
                      </div>
                    </td>
                  </tr>
                `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <!-- Alexa Control Settings -->
      <form id="alexa-settings-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Alexa Control Settings</h2>
              <div class="card-subtitle">Echo target IDs save to <code>config.json</code>; control preferences save to SQLite.</div>
            </div>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Echo Device ID (required for text commands &amp; sounds)</label>
              <input type="text" name="device_id" value="${esc(dev.device_id || "")}" />
            </div>
            <div class="field">
              <label>Media Player Entity (for volume slider)</label>
              <input type="text" name="media_player_entity" value="${esc(dev.media_player_entity || "")}" />
            </div>
            <div class="field">
              <label>Notify Announce Entity</label>
              <input type="text" name="announce_entity" value="${esc(dev.announce_entity || "")}" />
            </div>
            <div class="field">
              <label>Notify Speak Entity</label>
              <input type="text" name="speak_entity" value="${esc(dev.speak_entity || "")}" />
            </div>
            <div class="field">
              <label>Default Weather Location (optional)</label>
              <input type="text" name="alexa_default_weather_location" value="${esc(settings.alexa_default_weather_location || "")}" placeholder="e.g. Seattle" />
            </div>
            <div class="field">
              <label>Default Chime Sound ID</label>
              <input type="text" name="chime_sound" list="alexa-ctrl-chime-list" value="${esc(dev.chime_sound || "amzn_sfx_doorbell_chime_01")}" />
            </div>
            <div class="field">
              <label>Default Chimes Before Text Command (0 = none)</label>
              <input type="number" name="alexa_default_chime_before" min="0" max="5" value="${esc(settings.alexa_default_chime_before ?? 0)}" />
            </div>
            <div class="field">
              <label>Optional Command Prefix</label>
              <input type="text" name="alexa_command_prefix" value="${esc(settings.alexa_command_prefix || "")}" placeholder="Leave blank for normal commands" />
            </div>
          </div>
          <div style="margin-top:12px;">
            <label class="checkbox-row">
              <input type="checkbox" name="alexa_confirm_destructive" ${settings.alexa_confirm_destructive !== false ? "checked" : ""} />
              <span>Ask for confirmation before destructive commands (e.g. Cancel All Alarms / Timers)</span>
            </label>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save Alexa Control Settings</button>
        </div>
      </form>

      <!-- Recent Alexa Command History -->
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Recent Alexa Command History (${history.length})</h2>
            <div class="card-subtitle">Click Re-run to send any previous text command again.</div>
          </div>
        </div>
        ${
          history.length === 0
            ? `<div class="empty-state">No Alexa commands sent yet.</div>`
            : `
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Time (UTC)</th>
                      <th>Action</th>
                      <th>Command / Target</th>
                      <th style="text-align:right;">Re-run</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${history
                      .map(
                        (h) => `
                        <tr>
                          <td class="mono">${esc((h.created_at || "").replace("T", " ").slice(0, 19))}</td>
                          <td>${esc(h.title)}</td>
                          <td class="mono">${esc(h.source || "")}</td>
                          <td style="text-align:right;">
                            ${
                              h.source && !h.source.startsWith("media_player.") && !h.source.startsWith("amzn_sfx_")
                                ? `<button type="button" class="btn btn-secondary btn-xs" data-action="quick-cmd" data-cmd="${esc(h.source)}">▶ Re-run</button>`
                                : "—"
                            }
                          </td>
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
    `;
  }

  function render() {
    if (!overview) return;
    const dev = overview.device || {};
    const presets = overview.presets || [];
    const switchCount = presets.filter((p) => p.category === "switch").length;

    root.innerHTML = `
      <datalist id="alexa-ctrl-chime-list">
        ${COMMON_ALEXA_CHIMES.map((c) => `<option value="${esc(c)}"></option>`).join("")}
      </datalist>

      <div class="view-header">
        <div>
          <h1>Alexa Echo Control</h1>
          <p>Send free-form text commands to your Echo Dot, toggle smart switches, announce weather, set alarms &amp; timers, and manage control presets.</p>
        </div>
      </div>

      <div class="stat-row">
        <div class="stat-tile">
          <div class="stat-label">Echo Device ID</div>
          <div class="stat-value" style="font-size:14px;">${dev.device_id ? "Configured ✓" : "Missing ⚠"}</div>
          <div class="stat-detail mono">${esc(dev.device_id || "Set in Control Settings")}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Home Assistant</div>
          <div class="stat-value">${dev.token_configured ? "Ready" : "No Token"}</div>
          <div class="stat-detail">alexa_devices.send_text_command</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Smart Switches</div>
          <div class="stat-value">${switchCount}</div>
          <div class="stat-detail">${presets.length} total preset(s)</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Command History</div>
          <div class="stat-value">${(overview.history || []).length}</div>
          <div class="stat-detail">Recent Echo actions logged</div>
        </div>
      </div>

      <div class="subtabs">
        <button class="subtab ${activeSubtab === "controls" ? "active" : ""}" data-subtab="controls">⚡ Quick Controls &amp; Commands</button>
        <button class="subtab ${activeSubtab === "alarms" ? "active" : ""}" data-subtab="alarms">⏰ Alarms, Timers &amp; Reminders</button>
        <button class="subtab ${activeSubtab === "settings" ? "active" : ""}" data-subtab="settings">⚙ Control Settings &amp; Devices</button>
      </div>

      <div class="stack">
        ${
          activeSubtab === "controls"
            ? renderControlsPanel()
            : activeSubtab === "alarms"
              ? renderAlarmsPanel()
              : renderSettingsPanel()
        }
      </div>
    `;
    bindEvents();
  }

  function bindEvents() {
    root.querySelectorAll("[data-subtab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSubtab = btn.dataset.subtab;
        lastPreview = "";
        render();
      });
    });

    const slider = root.querySelector("#alexa-vol-slider");
    const volBadge = root.querySelector("#alexa-vol-badge");
    slider?.addEventListener("input", () => {
      if (volBadge) volBadge.textContent = `${slider.value}%`;
    });

    root.querySelector("#sched-alarm-rec")?.addEventListener("change", (ev) => {
      const wrap = root.querySelector("#custom-days-wrap");
      if (wrap) wrap.style.display = ev.target.value === "custom" ? "block" : "none";
    });

    root.querySelector("#sched-audio-picker")?.addEventListener("change", (ev) => {
      const inp = root.querySelector("#sched-audio-input");
      if (inp && ev.target.value) inp.value = ev.target.value;
    });

    // Create / Update Scheduled Background Notification Alarm
    root.querySelector("#sched-alarm-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const volRaw = String(fd.get("volume_level") || "").trim();
      const rec = String(fd.get("recurrence") || "daily");
      const checkedDays = Array.from(root.querySelectorAll(".custom-day-cb:checked"))
        .map((c) => c.value)
        .join(",");
      const alsoSync = fd.get("also_sync_alexa") === "on";
      const payload = {
        name: String(fd.get("name") || "").trim(),
        time_hm: String(fd.get("time_hm") || "07:00").trim(),
        recurrence: rec,
        days_of_week: rec === "custom" ? checkedDays : "",
        enabled: fd.get("enabled") === "on",
        notification_message: String(fd.get("notification_message") || "").trim(),
        notify_mode: String(fd.get("notify_mode") || "speak"),
        chimes_before: Number(fd.get("chimes_before") || 0),
        chimes_after: Number(fd.get("chimes_after") || 0),
        chime_sound: String(fd.get("chime_sound") || "").trim(),
        volume_level: volRaw !== "" ? Number(volRaw) : null,
        alexa_command: String(fd.get("alexa_command") || "").trim(),
        audio_source: String(fd.get("audio_source") || "").trim(),
      };
      try {
        let savedId = editingAlarmId;
        if (editingAlarmId) {
          await api(`/api/alexa/alarms/${editingAlarmId}`, {
            method: "PATCH",
            body: { ...payload, clear_volume_level: volRaw === "" },
          });
          toast(`Updated alarm '${payload.name}'`, "success");
        } else {
          const res = await api("/api/alexa/alarms", { method: "POST", body: payload });
          savedId = res.alarm.id;
          toast(`Saved background alarm '${payload.name}'`, "success");
        }
        if (alsoSync && savedId) {
          const syncRes = await api(`/api/alexa/alarms/${savedId}/sync-reminder`, {
            method: "POST",
            body: { dry_run: false },
          });
          toast(`Synced Alexa Reminder: "${syncRes.command}"`, "success");
        }
        editingAlarmId = null;
        alarmDraft = null;
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Free-form text command submit
    root.querySelector("#alexa-cmd-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const input = root.querySelector("#alexa-cmd-input");
      const command = input?.value.trim();
      if (!command) return;
      if (
        overview.settings?.alexa_confirm_destructive &&
        isDestructive(command) &&
        !confirm(`Send destructive command "${command}" to Alexa?`)
      ) {
        return;
      }
      try {
        const res = await api("/api/alexa/command", {
          method: "POST",
          body: { command, dry_run: false },
        });
        lastPreview = "";
        toast(`Sent to Alexa: "${res.command}"`, "success");
        if (input) input.value = "";
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Set Alarm form
    root.querySelector("#alexa-alarm-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const res = await api("/api/alexa/alarm", {
          method: "POST",
          body: {
            kind: "alarm",
            time: String(fd.get("time") || ""),
            recurrence: String(fd.get("recurrence") || "once"),
            label: String(fd.get("label") || "").trim(),
            dry_run: false,
          },
        });
        toast(`Sent to Alexa: "${res.command}"`, "success");
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Set Timer form
    root.querySelector("#alexa-timer-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const res = await api("/api/alexa/alarm", {
          method: "POST",
          body: {
            kind: "timer",
            duration_minutes: Number(fd.get("duration_minutes") || 0),
            duration_seconds: Number(fd.get("duration_seconds") || 0),
            label: String(fd.get("label") || "").trim(),
            dry_run: false,
          },
        });
        toast(`Sent to Alexa: "${res.command}"`, "success");
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Set Reminder form
    root.querySelector("#alexa-reminder-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const minsRaw = String(fd.get("duration_minutes") || "").trim();
      try {
        const res = await api("/api/alexa/alarm", {
          method: "POST",
          body: {
            kind: "reminder",
            time: String(fd.get("time") || "").trim() || null,
            duration_minutes: minsRaw ? Number(minsRaw) : null,
            label: String(fd.get("label") || "").trim(),
            dry_run: false,
          },
        });
        toast(`Sent to Alexa: "${res.command}"`, "success");
        ev.target.reset();
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Create / Update Preset form
    root.querySelector("#alexa-preset-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const payload = {
        name: String(fd.get("name") || "").trim(),
        category: String(fd.get("category") || "custom"),
        icon: String(fd.get("icon") || "⚡").trim(),
        command_text: String(fd.get("command_text") || "").trim(),
        off_command_text: String(fd.get("off_command_text") || "").trim(),
      };
      try {
        if (editingPresetId) {
          await api(`/api/alexa/presets/${editingPresetId}`, {
            method: "PATCH",
            body: payload,
          });
          toast(`Updated preset '${payload.name}'`, "success");
          editingPresetId = null;
        } else {
          await api("/api/alexa/presets", { method: "POST", body: payload });
          toast(`Added preset '${payload.name}'`, "success");
        }
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Save Alexa Control Settings
    root.querySelector("#alexa-settings-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const payload = {
        device_id: String(fd.get("device_id") || "").trim(),
        media_player_entity: String(fd.get("media_player_entity") || "").trim(),
        announce_entity: String(fd.get("announce_entity") || "").trim(),
        speak_entity: String(fd.get("speak_entity") || "").trim(),
        chime_sound: String(fd.get("chime_sound") || "").trim(),
        alexa_default_weather_location: String(
          fd.get("alexa_default_weather_location") || ""
        ).trim(),
        alexa_default_chime_before: Number(fd.get("alexa_default_chime_before") || 0),
        alexa_command_prefix: String(fd.get("alexa_command_prefix") || "").trim(),
        alexa_confirm_destructive: fd.get("alexa_confirm_destructive") === "on",
      };
      try {
        await api("/api/alexa/settings", { method: "PUT", body: payload });
        toast("Alexa control settings saved", "success");
        await loadAll();
        await refreshGlobalStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Button click actions
    root.querySelectorAll("[data-action]").forEach((el) => {
      el.addEventListener("click", async () => {
        const action = el.dataset.action;
        try {
          if (action === "goto-settings") {
            activeSubtab = "settings";
            render();
          } else if (action === "cmd-dry-run") {
            const command = root.querySelector("#alexa-cmd-input")?.value.trim();
            if (!command) return toast("Type a command first", "error");
            const res = await api("/api/alexa/command", {
              method: "POST",
              body: { command, dry_run: true },
            });
            lastPreview = `"${res.command}" → device ${res.device_id}`;
            render();
          } else if (action === "quick-cmd") {
            const cmd = el.dataset.cmd;
            if (
              overview.settings?.alexa_confirm_destructive &&
              isDestructive(cmd) &&
              !confirm(`Send "${cmd}" to Alexa?`)
            ) {
              return;
            }
            const res = await api("/api/alexa/command", {
              method: "POST",
              body: { command: cmd, dry_run: false },
            });
            toast(`Sent: "${res.command}"`, "success");
            await loadAll();
          } else if (action === "preset-trigger") {
            const pid = Number(el.dataset.id);
            const act = el.dataset.act || "run";
            const preset = (overview.presets || []).find((p) => p.id === pid);
            const targetCmd = act === "off" ? preset?.off_command_text : preset?.command_text;
            if (
              overview.settings?.alexa_confirm_destructive &&
              isDestructive(targetCmd) &&
              !confirm(`Run "${preset?.name}" (${targetCmd})?`)
            ) {
              return;
            }
            const res = await api(`/api/alexa/presets/${pid}/trigger`, {
              method: "POST",
              body: { action: act, dry_run: false },
            });
            toast(`Sent: "${res.command}"`, "success");
            await loadAll();
          } else if (action === "weather") {
            const loc = root.querySelector("#weather-loc-input")?.value.trim() || "";
            const res = await api("/api/alexa/weather", {
              method: "POST",
              body: { mode: el.dataset.mode, location: loc || null, dry_run: false },
            });
            toast(`Sent: "${res.command}"`, "success");
            await loadAll();
          } else if (action === "apply-volume" || action === "quick-vol") {
            const pct =
              action === "quick-vol"
                ? Number(el.dataset.pct)
                : Number(root.querySelector("#alexa-vol-slider")?.value || 50);
            const res = await api("/api/alexa/volume", {
              method: "POST",
              body: { volume_level: pct / 100, dry_run: false },
            });
            toast(`Echo volume set to ${res.volume_percent}%`, "success");
            await loadAll();
          } else if (action === "test-chime") {
            const res = await api("/api/alexa/sound", {
              method: "POST",
              body: { count: 1, dry_run: false },
            });
            toast(`Played sound: ${res.sound}`, "success");
            await loadAll();
          } else if (action === "quick-timer") {
            const mins = Number(el.dataset.mins);
            const res = await api("/api/alexa/alarm", {
              method: "POST",
              body: { kind: "timer", duration_minutes: mins, dry_run: false },
            });
            toast(`Sent: "${res.command}"`, "success");
            await loadAll();
          } else if (action === "alarm-preview") {
            const form = root.querySelector("#alexa-alarm-form");
            const fd = new FormData(form);
            const res = await api("/api/alexa/alarm", {
              method: "POST",
              body: {
                kind: "alarm",
                time: String(fd.get("time") || ""),
                recurrence: String(fd.get("recurrence") || "once"),
                label: String(fd.get("label") || "").trim(),
                dry_run: true,
              },
            });
            lastPreview = `"${res.command}"`;
            render();
          } else if (action === "preset-edit") {
            editingPresetId = Number(el.dataset.id);
            render();
          } else if (action === "preset-cancel-edit") {
            editingPresetId = null;
            render();
          } else if (action === "preset-delete") {
            if (!confirm("Delete this Alexa preset?")) return;
            await api(`/api/alexa/presets/${el.dataset.id}`, { method: "DELETE" });
            if (editingPresetId === Number(el.dataset.id)) editingPresetId = null;
            toast("Preset deleted", "info");
            await loadAll();
          } else if (action === "presets-reset") {
            if (!confirm("Reset all Alexa presets back to defaults (Living Room Light, Bedroom Lamp, Weather, Alarms, Routines)?")) {
              return;
            }
            await api("/api/alexa/presets/reset", { method: "POST" });
            editingPresetId = null;
            toast("Restored default Alexa presets", "success");
            await loadAll();
          } else if (action === "alarm-sched-toggle") {
            const next = el.dataset.next === "true";
            await api("/api/alexa/alarms/scheduler", {
              method: "POST",
              body: { enabled: next },
            });
            toast(next ? "Background alarm scheduler resumed" : "Background alarm scheduler paused", "info");
            await loadAll();
          } else if (action === "load-alarm-example") {
            const ex = (alarmsData.examples || [])[Number(el.dataset.idx)];
            if (ex) {
              editingAlarmId = null;
              alarmDraft = { ...ex };
              toast(`Loaded example '${ex.name}' into form — customize and click Save`, "info");
              render();
            }
          } else if (action === "alarm-cancel-edit") {
            editingAlarmId = null;
            alarmDraft = null;
            render();
          } else if (action === "sched-alarm-edit") {
            editingAlarmId = Number(el.dataset.id);
            alarmDraft = null;
            render();
          } else if (action === "sched-alarm-toggle") {
            const next = el.dataset.next === "true";
            await api(`/api/alexa/alarms/${el.dataset.id}`, {
              method: "PATCH",
              body: { enabled: next },
            });
            toast(next ? "Alarm enabled" : "Alarm disabled", "info");
            await loadAll();
          } else if (action === "sched-alarm-trigger") {
            const isDry = el.dataset.dry === "true";
            const res = await api(`/api/alexa/alarms/${el.dataset.id}/trigger`, {
              method: "POST",
              body: { dry_run: isDry, background: !isDry },
            });
            if (isDry) {
              const steps = (res.plan?.steps || []).map((s, i) => `${i + 1}. ${s}`).join("\n");
              lastPreview = `${res.plan?.name} (${res.plan?.time_hm}):\n${steps}\nNative Alexa Reminder cmd: "${res.plan?.alexa_reminder_command}"`;
              render();
            } else {
              toast(`Triggered '${res.plan?.name}' in background`, "success");
              await loadAll();
              await refreshGlobalStatus();
            }
          } else if (action === "sched-alarm-sync") {
            const res = await api(`/api/alexa/alarms/${el.dataset.id}/sync-reminder`, {
              method: "POST",
              body: { dry_run: false },
            });
            toast(`Synced Alexa Reminder: "${res.command}"`, "success");
            await loadAll();
          } else if (action === "sched-alarm-delete") {
            if (!confirm("Delete this scheduled notification alarm?")) return;
            await api(`/api/alexa/alarms/${el.dataset.id}`, { method: "DELETE" });
            if (editingAlarmId === Number(el.dataset.id)) editingAlarmId = null;
            toast("Scheduled alarm deleted", "info");
            await loadAll();
          } else if (action === "export-alarms-json") {
            const exp = await api("/api/alexa/alarms/export");
            alarmJsonText = JSON.stringify(exp, null, 2);
            toast(`Exported ${exp.alarms.length} alarm(s) into JSON editor`, "success");
            render();
          } else if (action === "import-alarms-json") {
            const raw = root.querySelector("#alarm-json-editor")?.value || "";
            const parsed = JSON.parse(raw);
            const list = Array.isArray(parsed) ? parsed : parsed.alarms;
            if (!Array.isArray(list) || list.length === 0) {
              return toast("JSON must contain a non-empty 'alarms' array", "error");
            }
            const replace = el.dataset.replace === "true";
            if (replace && !confirm("Replace ALL existing scheduled alarms with this JSON?")) {
              return;
            }
            const res = await api("/api/alexa/alarms/import", {
              method: "POST",
              body: { alarms: list, replace_existing: replace },
            });
            alarmJsonText = raw;
            toast(`Imported ${res.imported_count} scheduled alarm(s)`, "success");
            await loadAll();
          }
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  await loadAll();
  return { refresh: loadAll };
}
