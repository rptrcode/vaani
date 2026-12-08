/**
 * View 2: Kids Science News — Controls, Messages, Timer/Schedule, News Sources & Chimes.
 */

import { api, esc, toast } from "../api.js";

const COMMON_ALEXA_CHIMES = [
  "amzn_sfx_doorbell_chime_01",
  "amzn_sfx_doorbell_chime_02",
  "amzn_sfx_bell_short_chime_01",
  "amzn_sfx_bell_short_chime_02",
  "amzn_sfx_electronic_beep_01",
  "amzn_sfx_trumpet_bugle_04",
  "amzn_sfx_church_bell_1x_02",
];

export async function mountNewsView(root, { refreshGlobalStatus }) {
  let activeSubtab = "overview"; // 'overview' | 'messages' | 'timer' | 'sources' | 'stories'
  let newsState = null;
  let draftPool = [];
  let draftFeeds = [];
  let draftAtMinutes = [];
  let dryRunBatch = null;
  let feedTestResult = null;
  let storyFilter = "";

  async function loadAll() {
    newsState = await api("/api/news/status?include_stories=true");
    const cfg = newsState.config || {};
    draftPool = [...(cfg.announcements?.pool || [])];
    draftFeeds = [...(cfg.news?.feeds || [])];
    draftAtMinutes = [...(cfg.schedule?.at_minutes || [])];
    render();
  }

  function renderOverviewPanel() {
    const running = newsState.daemon_running;
    const previewHtml = dryRunBatch
      ? `
        <div class="card" style="border-color: rgba(79,140,255,0.45);">
          <div class="card-header">
            <div>
              <h2 class="card-title">Dry-Run Briefing Preview</h2>
              <div class="card-subtitle">Non-destructive preview (story cursor unchanged). ${dryRunBatch.titles?.length || 0} stories selected.</div>
            </div>
            <button class="btn btn-ghost btn-xs" data-action="close-preview">✕ Close</button>
          </div>
          <div class="stack" style="gap:10px;">
            <div class="inline-row">
              <span class="badge badge-pending">Chimes: ${dryRunBatch.chimes?.enabled ? `ON (${esc(dryRunBatch.chimes.sound)})` : "OFF"}</span>
              ${dryRunBatch.chimes?.enabled ? `<span class="badge badge-played">Before Intro: ×${dryRunBatch.chimes.before_intro}</span><span class="badge badge-played">Before Outro: ×${dryRunBatch.chimes.before_outro}</span><span class="badge badge-played">After Outro: ×${dryRunBatch.chimes.after_outro}</span>` : ""}
            </div>
            ${
              dryRunBatch.story_segments?.length
                ? dryRunBatch.story_segments
                    .map(
                      (seg, i) => `
                    <div>
                      <div class="field-hint">Segment ${i + 1}</div>
                      <div class="preview-box">${esc(seg)}</div>
                    </div>
                  `
                    )
                    .join("")
                : `<div class="preview-box">${esc(dryRunBatch.message || "")}</div>`
            }
            ${
              dryRunBatch.outro_message
                ? `<div><div class="field-hint">Outro</div><div class="preview-box">${esc(dryRunBatch.outro_message)}</div></div>`
                : ""
            }
          </div>
        </div>
      `
      : "";

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Scheduler &amp; Playback Controls</h2>
            <div class="card-subtitle">In-process background news scheduler managed by <code>vaani.service</code>.</div>
          </div>
          <span class="badge ${running ? "badge-running" : "badge-stopped"}">
            ${running ? `RUNNING (PID ${newsState.daemon_pid})` : "STOPPED"}
          </span>
        </div>

        <div class="inline-row" style="gap:10px;">
          ${
            running
              ? `<button class="btn btn-danger btn-sm" data-action="news-stop">■ Stop Scheduler</button>`
              : `
                <button class="btn btn-success btn-sm" data-action="news-start" data-immediate="false">▶ Start Scheduler</button>
                <button class="btn btn-primary btn-sm" data-action="news-start" data-immediate="true">▶ Start &amp; Play Now</button>
              `
          }
          <button class="btn btn-primary btn-sm" data-action="news-play-now">🔊 Play News Batch Now</button>
          <button class="btn btn-secondary btn-sm" data-action="news-dry-run">👁 Dry-Run Preview</button>
          <button class="btn btn-secondary btn-sm" data-action="news-fetch">↻ Fetch Feeds Now</button>
          <button class="btn btn-ghost btn-sm" data-action="news-reset-cursor">↺ Reset Story Cycle</button>
        </div>

        <div class="preview-box" style="margin-top:14px;">
          <strong>Next Announcement:</strong> ${esc(newsState.next_announcement || "(none configured)")}<br />
          <strong>Next Scheduled Run:</strong> ${esc(newsState.next_run_ist)} (${esc(newsState.next_update_spoken)})<br />
          <strong>Quiet Hours Status:</strong> ${newsState.within_allowed_hours ? "Allowed (will play)" : "Muted (outside allowed window)"}<br />
          <strong>Cache Updated:</strong> ${esc(newsState.cache_fetched_at)} • <strong>Last Played:</strong> ${esc(newsState.last_played_at)}
        </div>
      </div>

      ${previewHtml}

      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Quick Speak on Echo Dot (Custom TTS)</h2>
            <div class="card-subtitle">Speak any one-off announcement immediately on Alexa via Home Assistant.</div>
          </div>
        </div>
        <form id="custom-speak-form" class="stack" style="gap:12px;">
          <textarea name="text" placeholder="Hey everyone, dinner is ready!" required></textarea>
          <div class="form-grid">
            <div class="field">
              <label>Chimes Before</label>
              <input type="number" name="chimes_before" min="0" max="10" value="0" />
            </div>
            <div class="field">
              <label>Chimes After</label>
              <input type="number" name="chimes_after" min="0" max="10" value="0" />
            </div>
            <div class="field">
              <label>Override Chime Sound (optional)</label>
              <input type="text" name="sound" list="alexa-chime-list" placeholder="Default from config" />
            </div>
          </div>
          <div class="inline-row">
            <button type="submit" class="btn btn-primary btn-sm">🗣 Speak Now</button>
            <button type="button" class="btn btn-ghost btn-sm" data-action="speak-dry-run">👁 Dry-Run Clean Text</button>
          </div>
        </form>
      </div>
    `;
  }

  function renderMessagesPanel() {
    const ann = newsState.config?.announcements || {};
    const news = newsState.config?.news || {};
    const chimes = newsState.config?.chimes || {};
    const renderedPool = newsState.rendered_pool || [];

    return `
      <form id="news-messages-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Announcement Message Pool (${draftPool.length})</h2>
              <div class="card-subtitle">Supports placeholders <code>{interval}</code> (e.g. "30-minute", "hourly") and <code>{interval_minutes}</code>.</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" data-action="pool-add">+ Add Message</button>
          </div>

          <div class="form-grid" style="margin-bottom:14px;">
            <div class="field">
              <label>Selection Mode</label>
              <select name="selection_mode">
                <option value="rotate" ${ann.selection_mode !== "random" ? "selected" : ""}>Rotate sequentially</option>
                <option value="random" ${ann.selection_mode === "random" ? "selected" : ""}>Random (no immediate repeat)</option>
              </select>
            </div>
            <div class="field" style="justify-content:flex-end;">
              <label class="checkbox-row"><input type="checkbox" name="announce_time" ${ann.announce_time ? "checked" : ""} /> Speak current IST time after announcement</label>
              <label class="checkbox-row" style="margin-top:6px;"><input type="checkbox" name="announce_next_update" ${ann.announce_next_update ? "checked" : ""} /> Announce next scheduled update time after outro</label>
            </div>
          </div>

          <div class="item-list" id="pool-editor-list">
            ${
              draftPool.length === 0
                ? `<div class="empty-state">No custom announcements yet. Click "+ Add Message".</div>`
                : draftPool
                    .map(
                      (msg, idx) => `
                    <div class="list-row">
                      <div class="list-main">
                        <input type="text" class="pool-msg-input" data-idx="${idx}" value="${esc(msg)}" placeholder="Announcement message…" />
                        ${
                          renderedPool[idx] && renderedPool[idx] !== msg
                            ? `<div class="field-hint" style="margin-top:4px;">Rendered: ${esc(renderedPool[idx])}</div>`
                            : ""
                        }
                      </div>
                      <div class="list-actions">
                        <button type="button" class="btn btn-ghost btn-xs" data-action="pool-move" data-dir="up" data-idx="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
                        <button type="button" class="btn btn-ghost btn-xs" data-action="pool-move" data-dir="down" data-idx="${idx}" ${idx === draftPool.length - 1 ? "disabled" : ""}>↓</button>
                        <button type="button" class="btn btn-danger btn-xs" data-action="pool-remove" data-idx="${idx}">✕</button>
                      </div>
                    </div>
                  `
                    )
                    .join("")
            }
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">Intro &amp; Outro Spoken Scripts</h2>
          </div>
          <div class="stack" style="gap:12px;">
            <div class="field">
              <label>Intro Text Pool (one per line, rotated before story #1)</label>
              <textarea name="intro_text" rows="4">${esc(Array.isArray(news.intro_text) ? news.intro_text.join("\n") : (news.intro_text ?? ""))}</textarea>
            </div>
            <div class="field">
              <label>Outro Text Pool (one per line, rotated after final story)</label>
              <textarea name="outro_text" rows="4">${esc(Array.isArray(news.outro_text) ? news.outro_text.join("\n") : (news.outro_text ?? ""))}</textarea>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">Alexa Chimes &amp; Speech Pacing</h2>
          </div>
          <div style="margin-bottom:12px;">
            <label class="checkbox-row"><input type="checkbox" name="chimes_enabled" ${chimes.enabled ? "checked" : ""} /> Enable Alexa sound chimes around intro and outro</label>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Alexa Chime Sound ID</label>
              <input type="text" name="chimes_sound" list="alexa-chime-list" value="${esc(chimes.sound || "amzn_sfx_doorbell_chime_01")}" />
            </div>
            <div class="field">
              <label>Chimes Before Intro</label>
              <input type="number" name="before_intro" min="0" max="5" value="${esc(chimes.before_intro ?? 1)}" />
            </div>
            <div class="field">
              <label>Chimes Before Outro</label>
              <input type="number" name="before_outro" min="0" max="5" value="${esc(chimes.before_outro ?? 1)}" />
            </div>
            <div class="field">
              <label>Chimes After Outro</label>
              <input type="number" name="after_outro" min="0" max="5" value="${esc(chimes.after_outro ?? 2)}" />
            </div>
            <div class="field">
              <label>Chime Duration (seconds)</label>
              <input type="number" name="chime_duration_seconds" min="0.5" max="15" step="0.5" value="${esc(chimes.chime_duration_seconds ?? 3.5)}" />
            </div>
            <div class="field">
              <label>Min Gap Between Calls (s)</label>
              <input type="number" name="min_call_gap_seconds" min="0.5" max="10" step="0.5" value="${esc(chimes.min_call_gap_seconds ?? 1.5)}" />
            </div>
            <div class="field">
              <label>Alexa Speech Rate (e.g. 85%, 90%, 100%, slow)</label>
              <input type="text" name="speech_rate" value="${esc(chimes.speech_rate || "85%")}" />
            </div>
            <div class="field">
              <label>Speech Words / Second</label>
              <input type="number" name="speech_words_per_second" min="0.5" max="6" step="0.1" value="${esc(chimes.speech_words_per_second ?? 2.2)}" />
            </div>
            <div class="field">
              <label>Speech Buffer (seconds)</label>
              <input type="number" name="speech_buffer_seconds" min="0" max="20" step="0.5" value="${esc(chimes.speech_buffer_seconds ?? 3)}" />
            </div>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save Messages, Scripts &amp; Chimes</button>
        </div>
      </form>
    `;
  }

  function renderTimerPanel() {
    const sched = newsState.config?.schedule || {};
    const qh = sched.quiet_hours || {};

    return `
      <form id="news-timer-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Schedule &amp; Timer Configuration</h2>
              <div class="card-subtitle">Changes apply automatically on the next daemon cycle — no Home Assistant restart needed.</div>
            </div>
          </div>

          <div class="preview-box" style="margin-bottom:14px;">
            <strong>Computed Next Run:</strong> ${esc(newsState.next_run_ist)} (${Math.round((newsState.next_run_in_seconds || 0) / 60)} min from now)
          </div>

          <div class="form-grid" style="margin-bottom:14px;">
            <div class="field">
              <label>Interval Minutes (used for {interval} label &amp; fallback timer)</label>
              <input type="number" name="interval_minutes" min="1" max="1440" value="${esc(sched.interval_minutes ?? 30)}" />
            </div>
            <div class="field">
              <label>Align to Minute (when interval = 60 and At-Minutes is empty)</label>
              <input type="number" name="align_to_minute" min="0" max="59" value="${esc(sched.align_to_minute ?? 0)}" />
            </div>
          </div>

          <div class="field">
            <label>Play at Specific Minutes Every Hour (overrides interval timer when non-empty)</label>
            <div class="chip-list" style="margin:6px 0 8px;">
              ${
                draftAtMinutes.length === 0
                  ? `<span class="field-hint">None set — using fixed interval (${esc(sched.interval_minutes ?? 30)} min).</span>`
                  : draftAtMinutes
                      .map(
                        (m) => `
                      <span class="chip">
                        :${String(m).padStart(2, "0")}
                        <button type="button" data-action="min-remove" data-min="${m}" title="Remove">×</button>
                      </span>
                    `
                      )
                      .join("")
              }
            </div>
            <div class="inline-row">
              <input type="number" id="new-at-minute" min="0" max="59" placeholder="0 – 59" style="width:110px;" />
              <button type="button" class="btn btn-secondary btn-sm" data-action="min-add">+ Add Minute</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="min-preset" data-preset="0,30">Preset :00, :30</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="min-preset" data-preset="15,45">Preset :15, :45</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="min-preset" data-preset="0,15,30,45">Every 15m</button>
              <button type="button" class="btn btn-ghost btn-sm" data-action="min-clear">Use Interval Only</button>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Quiet Hours (Allowed Playback Window)</h2>
              <div class="card-subtitle">When enabled, scheduled news only plays between the allowed start and end times.</div>
            </div>
          </div>
          <div style="margin-bottom:12px;">
            <label class="checkbox-row">
              <input type="checkbox" name="qh_enabled" ${qh.enabled ? "checked" : ""} />
              <span>Enforce allowed playback window</span>
            </label>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Allow Playback After (HH:MM:SS)</label>
              <input type="text" name="qh_after" value="${esc(qh.after || "08:00:00")}" placeholder="08:00:00" />
            </div>
            <div class="field">
              <label>Allow Playback Before (HH:MM:SS)</label>
              <input type="text" name="qh_before" value="${esc(qh.before || "21:00:00")}" placeholder="21:00:00" />
            </div>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save Timer &amp; Quiet Hours</button>
        </div>
      </form>
    `;
  }

  function renderSourcesPanel() {
    const news = newsState.config?.news || {};
    const testHtml = feedTestResult
      ? `
        <div class="preview-box" style="margin-top:10px; border-color: rgba(46,204,113,0.45);">
          <strong>✓ Feed OK:</strong> ${esc(feedTestResult.source)} (${feedTestResult.story_count} stories)<br />
          ${(feedTestResult.sample_titles || []).map((t, i) => `${i + 1}. ${esc(t)}`).join("<br />")}
        </div>
      `
      : "";

    return `
      <form id="news-sources-form" class="stack">
        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">RSS / Atom News Sources (${draftFeeds.length})</h2>
              <div class="card-subtitle">Add any RSS 2.0 or Atom feed URL and test it before saving.</div>
            </div>
          </div>

          <div class="inline-row" style="margin-bottom:12px;">
            <input type="url" id="new-feed-url" class="inline-grow" placeholder="https://www.snexplores.org/feed" />
            <button type="button" class="btn btn-secondary btn-sm" data-action="feed-test-new">🧪 Test URL</button>
            <button type="button" class="btn btn-primary btn-sm" data-action="feed-add">+ Add Source</button>
          </div>

          ${testHtml}

          <div class="item-list" style="margin-top:12px;">
            ${
              draftFeeds.length === 0
                ? `<div class="empty-state">No news sources configured.</div>`
                : draftFeeds
                    .map(
                      (url, idx) => `
                    <div class="list-row">
                      <div class="list-main">
                        <input type="url" class="feed-url-input" data-idx="${idx}" value="${esc(url)}" />
                      </div>
                      <div class="list-actions">
                        <button type="button" class="btn btn-secondary btn-xs" data-action="feed-test-idx" data-idx="${idx}">🧪 Test</button>
                        <button type="button" class="btn btn-danger btn-xs" data-action="feed-remove" data-idx="${idx}">✕</button>
                      </div>
                    </div>
                  `
                    )
                    .join("")
            }
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">Story Selection &amp; Cache Settings</h2>
          </div>
          <div class="form-grid">
            <div class="field">
              <label>Stories per Play</label>
              <input type="number" name="stories_per_play" min="1" max="20" value="${esc(news.stories_per_play ?? 5)}" />
            </div>
            <div class="field">
              <label>Pause Between Stories (seconds)</label>
              <input type="number" name="pause_between_stories_seconds" min="0" max="30" step="0.5" value="${esc(news.pause_between_stories_seconds ?? 3)}" />
            </div>
            <div class="field">
              <label>Max TTS Characters</label>
              <input type="number" name="max_chars" min="250" max="8000" step="50" value="${esc(news.max_chars ?? 2000)}" />
            </div>
            <div class="field">
              <label>Auto-Refresh Cache Every (hours)</label>
              <input type="number" name="cache_refresh_hours" min="0.5" max="168" step="0.5" value="${esc(news.cache_refresh_hours ?? 12)}" />
            </div>
            <div class="field">
              <label>Max Cached Stories</label>
              <input type="number" name="max_cached_stories" min="5" max="1000" value="${esc(news.max_cached_stories ?? 150)}" />
            </div>
            <div class="field">
              <label>HTTP Fetch Timeout (seconds)</label>
              <input type="number" name="timeout_seconds" min="2" max="60" value="${esc(news.timeout_seconds ?? 10)}" />
            </div>
          </div>
          <div style="margin-top:12px;">
            <label class="checkbox-row">
              <input type="checkbox" name="shuffle_stories" ${news.shuffle_stories ? "checked" : ""} />
              <span>Shuffle cached stories (and reshuffle automatically at the end of each cycle)</span>
            </label>
          </div>
        </div>

        <div>
          <button type="submit" class="btn btn-primary">💾 Save News Sources &amp; Settings</button>
        </div>
      </form>
    `;
  }

  function renderStoriesPanel() {
    const allStories = newsState.stories || [];
    const q = storyFilter.trim().toLowerCase();
    const stories = q
      ? allStories.filter(
          (s) =>
            s.title.toLowerCase().includes(q) ||
            s.source.toLowerCase().includes(q) ||
            s.summary.toLowerCase().includes(q)
        )
      : allStories;

    return `
      <div class="card">
        <div class="card-header">
          <div>
            <h2 class="card-title">Cached Stories (${stories.length} / ${allStories.length})</h2>
            <div class="card-subtitle">Cursor at #${newsState.story_cursor + 1} • ${newsState.remaining_in_cycle} remaining in current cycle</div>
          </div>
          <div class="inline-row">
            <input type="text" id="story-filter-input" placeholder="Search stories…" value="${esc(storyFilter)}" style="width:220px;" />
            <button class="btn btn-secondary btn-sm" data-action="news-fetch">↻ Refetch Feeds</button>
          </div>
        </div>

        ${
          stories.length === 0
            ? `<div class="empty-state">No cached stories found. Click "Refetch Feeds" to download today's science news.</div>`
            : `
              <div class="item-list" style="max-height:560px; overflow:auto;">
                ${stories
                  .map(
                    (s) => `
                  <div class="list-row ${s.is_next ? "is-playing" : ""}">
                    <div class="list-main">
                      <div class="list-title">
                        <span class="mono" style="color:var(--text-muted); margin-right:6px;">#${s.index + 1}</span>
                        ${s.is_next ? `<span class="badge badge-playing" style="margin-right:6px;">NEXT UP</span>` : ""}
                        ${esc(s.title)}
                      </div>
                      <div style="font-size:12.5px; color:var(--text-muted); margin-top:4px;">${esc(s.summary.slice(0, 240))}${s.summary.length > 240 ? "…" : ""}</div>
                      <div class="list-meta" style="margin-top:4px;">
                        <span>${esc(s.source)}</span>
                        ${s.link ? `<a href="${esc(s.link)}" target="_blank" rel="noopener">Open Article ↗</a>` : ""}
                      </div>
                    </div>
                  </div>
                `
                  )
                  .join("")}
              </div>
            `
        }
      </div>
    `;
  }

  function render() {
    if (!newsState) return;
    root.innerHTML = `
      <datalist id="alexa-chime-list">
        ${COMMON_ALEXA_CHIMES.map((c) => `<option value="${esc(c)}"></option>`).join("")}
      </datalist>

      <div class="view-header">
        <div>
          <h1>Kids Science News</h1>
          <p>Manage the hourly/scheduled Alexa science briefings, custom announcement pool, timers, quiet hours, and RSS news sources.</p>
        </div>
      </div>

      <div class="stat-row">
        <div class="stat-tile">
          <div class="stat-label">Scheduler</div>
          <div class="stat-value">${newsState.daemon_running ? "Running" : "Stopped"}</div>
          <div class="stat-detail">${newsState.daemon_running ? `PID ${newsState.daemon_pid}` : "Click Start Scheduler below"}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Next Run (IST)</div>
          <div class="stat-value" style="font-size:15px;">${esc(newsState.next_run_ist)}</div>
          <div class="stat-detail">${newsState.within_allowed_hours ? "Inside allowed hours" : "Paused by quiet hours"}</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Cached Stories</div>
          <div class="stat-value">${newsState.remaining_in_cycle} / ${newsState.cached_total}</div>
          <div class="stat-detail">Remaining in current cycle</div>
        </div>
        <div class="stat-tile">
          <div class="stat-label">Sources &amp; Messages</div>
          <div class="stat-value">${draftFeeds.length} feeds • ${draftPool.length} msgs</div>
          <div class="stat-detail">${newsState.token_configured ? "HA Token configured ✓" : "⚠ HA Token missing"}</div>
        </div>
      </div>

      <div class="subtabs">
        <button class="subtab ${activeSubtab === "overview" ? "active" : ""}" data-subtab="overview">⚡ Controls &amp; Custom TTS</button>
        <button class="subtab ${activeSubtab === "messages" ? "active" : ""}" data-subtab="messages">💬 Messages &amp; Chimes</button>
        <button class="subtab ${activeSubtab === "timer" ? "active" : ""}" data-subtab="timer">⏱ Timer &amp; Quiet Hours</button>
        <button class="subtab ${activeSubtab === "sources" ? "active" : ""}" data-subtab="sources">📰 News Sources (${draftFeeds.length})</button>
        <button class="subtab ${activeSubtab === "stories" ? "active" : ""}" data-subtab="stories">📚 Cached Stories (${newsState.cached_total})</button>
      </div>

      <div class="stack">
        ${
          activeSubtab === "overview"
            ? renderOverviewPanel()
            : activeSubtab === "messages"
              ? renderMessagesPanel()
              : activeSubtab === "timer"
                ? renderTimerPanel()
                : activeSubtab === "sources"
                  ? renderSourcesPanel()
                  : renderStoriesPanel()
        }
      </div>
    `;
    bindEvents();
  }

  function syncDraftPoolFromDom() {
    const inputs = root.querySelectorAll(".pool-msg-input");
    if (inputs.length) {
      draftPool = Array.from(inputs).map((i) => i.value);
    }
  }

  function syncDraftFeedsFromDom() {
    const inputs = root.querySelectorAll(".feed-url-input");
    if (inputs.length) {
      draftFeeds = Array.from(inputs).map((i) => i.value);
    }
  }

  function bindEvents() {
    root.querySelectorAll("[data-subtab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncDraftPoolFromDom();
        syncDraftFeedsFromDom();
        activeSubtab = btn.dataset.subtab;
        render();
      });
    });

    root.querySelector("#story-filter-input")?.addEventListener("input", (ev) => {
      storyFilter = ev.target.value;
      render();
      const el = root.querySelector("#story-filter-input");
      if (el) {
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      }
    });

    root.querySelectorAll("[data-action]").forEach((el) => {
      el.addEventListener("click", async () => {
        const action = el.dataset.action;
        try {
          if (action === "news-start") {
            const immediate = el.dataset.immediate === "true";
            const res = await api("/api/news/start", {
              method: "POST",
              body: { play_immediately: immediate },
            });
            toast(res.message || "Scheduler started", "success");
            await loadAll();
            await refreshGlobalStatus();
          } else if (action === "news-stop") {
            const res = await api("/api/news/stop", { method: "POST" });
            toast(res.message || "Scheduler stopped", "info");
            await loadAll();
            await refreshGlobalStatus();
          } else if (action === "news-fetch") {
            el.disabled = true;
            toast("Fetching RSS feeds…", "info");
            const res = await api("/api/news/fetch", { method: "POST" });
            toast(`Cached ${res.result?.count ?? 0} stories`, res.ok ? "success" : "error");
            await loadAll();
            await refreshGlobalStatus();
          } else if (action === "news-play-now") {
            el.disabled = true;
            toast("Sending science news briefing to Echo Dot…", "info");
            const res = await api("/api/news/play-now", {
              method: "POST",
              body: { dry_run: false },
            });
            toast(`Played ${res.batch?.titles?.length || 0} stories on Echo`, "success");
            await loadAll();
          } else if (action === "news-dry-run") {
            el.disabled = true;
            const res = await api("/api/news/play-now", {
              method: "POST",
              body: { dry_run: true },
            });
            dryRunBatch = res.batch;
            toast("Generated dry-run preview", "success");
            render();
          } else if (action === "close-preview") {
            dryRunBatch = null;
            render();
          } else if (action === "news-reset-cursor") {
            await api("/api/news/reset-cursor", { method: "POST" });
            toast("Story cycle reset to story #1", "info");
            await loadAll();
          } else if (action === "speak-dry-run") {
            const form = root.querySelector("#custom-speak-form");
            const fd = new FormData(form);
            const text = String(fd.get("text") || "").trim();
            if (!text) return toast("Enter text to preview", "error");
            const res = await api("/api/news/speak", {
              method: "POST",
              body: {
                text,
                dry_run: true,
                chimes_before: Number(fd.get("chimes_before") || 0),
                chimes_after: Number(fd.get("chimes_after") || 0),
                sound: String(fd.get("sound") || "").trim() || null,
              },
            });
            toast(`Cleaned TTS: "${res.result.text}"`, "info", 5000);
          } else if (action === "pool-add") {
            syncDraftPoolFromDom();
            draftPool.push("Hey! Time for your {interval} science news!");
            render();
          } else if (action === "pool-remove") {
            syncDraftPoolFromDom();
            draftPool.splice(Number(el.dataset.idx), 1);
            render();
          } else if (action === "pool-move") {
            syncDraftPoolFromDom();
            const idx = Number(el.dataset.idx);
            if (el.dataset.dir === "up" && idx > 0) {
              [draftPool[idx - 1], draftPool[idx]] = [draftPool[idx], draftPool[idx - 1]];
            } else if (el.dataset.dir === "down" && idx < draftPool.length - 1) {
              [draftPool[idx + 1], draftPool[idx]] = [draftPool[idx], draftPool[idx + 1]];
            }
            render();
          } else if (action === "min-add") {
            const val = Number(root.querySelector("#new-at-minute")?.value);
            if (Number.isNaN(val) || val < 0 || val > 59) {
              return toast("Enter a minute between 0 and 59", "error");
            }
            if (!draftAtMinutes.includes(val)) {
              draftAtMinutes.push(val);
              draftAtMinutes.sort((a, b) => a - b);
            }
            render();
          } else if (action === "min-remove") {
            const m = Number(el.dataset.min);
            draftAtMinutes = draftAtMinutes.filter((x) => x !== m);
            render();
          } else if (action === "min-preset") {
            draftAtMinutes = el.dataset.preset.split(",").map(Number);
            render();
          } else if (action === "min-clear") {
            draftAtMinutes = [];
            render();
          } else if (action === "feed-add") {
            syncDraftFeedsFromDom();
            const url = root.querySelector("#new-feed-url")?.value.trim();
            if (!url) return toast("Enter an RSS/Atom feed URL", "error");
            if (!draftFeeds.includes(url)) draftFeeds.push(url);
            render();
          } else if (action === "feed-remove") {
            syncDraftFeedsFromDom();
            draftFeeds.splice(Number(el.dataset.idx), 1);
            render();
          } else if (action === "feed-test-new" || action === "feed-test-idx") {
            syncDraftFeedsFromDom();
            const url =
              action === "feed-test-new"
                ? root.querySelector("#new-feed-url")?.value.trim()
                : draftFeeds[Number(el.dataset.idx)];
            if (!url) return toast("Enter a feed URL to test", "error");
            el.disabled = true;
            toast("Testing RSS feed…", "info");
            feedTestResult = await api("/api/news/test-feed", {
              method: "POST",
              body: { url },
            });
            toast(`Feed valid: ${feedTestResult.story_count} stories found`, "success");
            render();
          }
        } catch (err) {
          toast(err.message, "error");
        } finally {
          el.disabled = false;
        }
      });
    });

    // Custom TTS Speak form
    root.querySelector("#custom-speak-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const text = String(fd.get("text") || "").trim();
      if (!text) return;
      try {
        await api("/api/news/speak", {
          method: "POST",
          body: {
            text,
            dry_run: false,
            chimes_before: Number(fd.get("chimes_before") || 0),
            chimes_after: Number(fd.get("chimes_after") || 0),
            sound: String(fd.get("sound") || "").trim() || null,
          },
        });
        toast("Spoke custom message on Echo Dot", "success");
        ev.target.reset();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Save Messages & Chimes
    root.querySelector("#news-messages-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      syncDraftPoolFromDom();
      const fd = new FormData(ev.target);
      const payload = {
        announcements: {
          selection_mode: String(fd.get("selection_mode") || "rotate"),
          announce_time: fd.get("announce_time") === "on",
          announce_next_update: fd.get("announce_next_update") === "on",
          pool: draftPool.map((m) => m.trim()).filter(Boolean),
        },
        news: {
          intro_text: String(fd.get("intro_text") || "")
            .split(/\r?\n/)
            .map((s) => s.trim())
            .filter(Boolean),
          outro_text: String(fd.get("outro_text") || "")
            .split(/\r?\n/)
            .map((s) => s.trim())
            .filter(Boolean),
        },
        chimes: {
          enabled: fd.get("chimes_enabled") === "on",
          sound: String(fd.get("chimes_sound") || "amzn_sfx_doorbell_chime_01").trim(),
          before_intro: Number(fd.get("before_intro") || 0),
          before_outro: Number(fd.get("before_outro") || 0),
          after_outro: Number(fd.get("after_outro") || 0),
          chime_duration_seconds: Number(fd.get("chime_duration_seconds") || 3.5),
          min_call_gap_seconds: Number(fd.get("min_call_gap_seconds") || 1.5),
          speech_rate: String(fd.get("speech_rate") || "85%").trim(),
          speech_words_per_second: Number(fd.get("speech_words_per_second") || 2.2),
          speech_buffer_seconds: Number(fd.get("speech_buffer_seconds") || 3),
        },
      };
      try {
        await api("/api/news/config", { method: "PUT", body: payload });
        toast("Saved messages, scripts & chimes to config.json", "success");
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Save Timer & Quiet Hours
    root.querySelector("#news-timer-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const payload = {
        schedule: {
          interval_minutes: Number(fd.get("interval_minutes") || 30),
          align_to_minute: Number(fd.get("align_to_minute") || 0),
          at_minutes: draftAtMinutes,
          quiet_hours: {
            enabled: fd.get("qh_enabled") === "on",
            after: String(fd.get("qh_after") || "08:00:00").trim(),
            before: String(fd.get("qh_before") || "21:00:00").trim(),
          },
        },
      };
      try {
        await api("/api/news/config", { method: "PUT", body: payload });
        toast("Saved schedule & quiet hours to config.json", "success");
        await loadAll();
        await refreshGlobalStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Save News Sources & Story Settings
    root.querySelector("#news-sources-form")?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      syncDraftFeedsFromDom();
      const fd = new FormData(ev.target);
      const payload = {
        news: {
          feeds: draftFeeds.map((u) => u.trim()).filter(Boolean),
          stories_per_play: Number(fd.get("stories_per_play") || 5),
          pause_between_stories_seconds: Number(fd.get("pause_between_stories_seconds") || 0),
          max_chars: Number(fd.get("max_chars") || 2000),
          cache_refresh_hours: Number(fd.get("cache_refresh_hours") || 12),
          max_cached_stories: Number(fd.get("max_cached_stories") || 150),
          timeout_seconds: Number(fd.get("timeout_seconds") || 10),
          shuffle_stories: fd.get("shuffle_stories") === "on",
        },
      };
      try {
        await api("/api/news/config", { method: "PUT", body: payload });
        toast("Saved news sources & settings to config.json", "success");
        await loadAll();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  await loadAll();
  return { refresh: loadAll };
}
