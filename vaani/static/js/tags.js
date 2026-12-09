/**
 * Shared Tag UI helpers & lightweight Tag Picker modal for Vaani.
 *
 * Used across YouTube Queue, Saved Playlists, Cached MP3s, Tagged Library,
 * and Local Audio Browser so adding/removing tags works identically everywhere.
 */

import { api, esc, toast } from "./api.js";

/**
 * Parse comma-separated tag text into a deduplicated array of trimmed strings.
 */
export function parseTagInput(raw) {
  const seen = new Set();
  const out = [];
  for (const part of String(raw || "").split(",")) {
    const cleaned = part.trim().replace(/\s+/g, " ");
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(cleaned.slice(0, 60));
  }
  return out;
}

/**
 * Render inline tag pills + "+ Tag" button for a media item.
 *
 * @param {object} item - Media item with `media_key`, `tags`, `source_type`, `source`/`path`, `title`, etc.
 * @param {object} [opts]
 * @param {string} [opts.defaultSourceType] - Fallback source_type ('youtube' | 'cached' | 'local')
 */
export function renderItemTagsHtml(item, { defaultSourceType = "" } = {}) {
  const tags = Array.isArray(item.tags) ? item.tags : [];
  const mediaKey = item.media_key || "";
  const sourceType = item.source_type || defaultSourceType || "local";
  const source = item.source || item.path || "";
  const localPath = item.local_path || item.path || "";
  const title = item.title || item.stem || item.name || source;
  const uploader = item.uploader || "";
  const videoId = item.video_id || "";
  const duration = item.duration_seconds ?? "";

  const pills = tags
    .map(
      (t) => `
      <span class="tag-pill" ${t.color ? `style="--tag-color:${esc(t.color)}"` : ""}>
        <span class="tag-pill-label">#${esc(t.name)}</span>
        <button
          type="button"
          class="tag-pill-remove"
          data-action="tag-remove-item"
          data-media-key="${esc(mediaKey)}"
          data-tag-id="${t.id}"
          data-tag-name="${esc(t.name)}"
          title="Remove tag '${esc(t.name)}'"
          aria-label="Remove tag ${esc(t.name)}"
        >×</button>
      </span>
    `
    )
    .join("");

  return `
    <div class="tag-row">
      ${pills}
      <button
        type="button"
        class="tag-add-btn"
        data-action="tag-add-item"
        data-media-key="${esc(mediaKey)}"
        data-source-type="${esc(sourceType)}"
        data-source="${esc(source)}"
        data-local-path="${esc(localPath)}"
        data-title="${esc(title)}"
        data-uploader="${esc(uploader)}"
        data-vid="${esc(videoId)}"
        data-duration="${esc(duration)}"
        data-current-tags="${esc(tags.map((t) => t.name).join(","))}"
        title="Add tags to this track"
      >+ Tag</button>
    </div>
  `;
}

/**
 * Remove a single tag from a media item via API.
 */
export async function removeTagFromItem(mediaKey, tagId, tagName = "") {
  const res = await api("/api/tags/unassign", {
    method: "POST",
    body: {
      media_key: mediaKey,
      tag_id: tagId ? Number(tagId) : null,
      tag_name: tagName || null,
    },
  });
  return res;
}

/**
 * Assign tags to a single media item via API.
 */
export async function assignTagsToItem(target, tags) {
  return api("/api/tags/assign", {
    method: "POST",
    body: {
      source_type: target.source_type,
      source: target.source,
      local_path: target.local_path || "",
      title: target.title || "",
      uploader: target.uploader || "",
      video_id: target.video_id || "",
      duration_seconds:
        target.duration_seconds !== "" && target.duration_seconds !== null && target.duration_seconds !== undefined
          ? Number(target.duration_seconds)
          : null,
      media_key: target.media_key || null,
      tags,
    },
  });
}

/**
 * Extract target metadata from a `+ Tag` button's data-* attributes.
 */
export function targetFromButton(el) {
  return {
    media_key: el.dataset.mediaKey || "",
    source_type: el.dataset.sourceType || "local",
    source: el.dataset.source || "",
    local_path: el.dataset.localPath || "",
    title: el.dataset.title || "",
    uploader: el.dataset.uploader || "",
    video_id: el.dataset.vid || "",
    duration_seconds: el.dataset.duration ? Number(el.dataset.duration) : null,
    current_tags: parseTagInput(el.dataset.currentTags || ""),
  };
}

/**
 * Open a clean modal dialog to pick existing tags or enter new tag(s).
 * Resolves to an array of chosen tag names, or `null` if cancelled.
 *
 * @param {object} opts
 * @param {string} opts.heading
 * @param {string} [opts.subtitle]
 * @param {Array<{id:number, name:string, item_count?:number}>} [opts.allTags]
 * @param {string[]} [opts.currentTags]
 * @returns {Promise<string[] | null>}
 */
export function openTagPickerModal({
  heading = "Add Tags",
  subtitle = "",
  allTags = [],
  currentTags = [],
} = {}) {
  return new Promise((resolve) => {
    const currentSet = new Set(currentTags.map((t) => t.toLowerCase()));
    const picked = new Set();

    const backdrop = document.createElement("div");
    backdrop.className = "tag-modal-backdrop";

    const availableSuggestions = allTags.filter(
      (t) => !currentSet.has(String(t.name || "").toLowerCase())
    );

    backdrop.innerHTML = `
      <div class="tag-modal" role="dialog" aria-modal="true" aria-label="${esc(heading)}">
        <div class="tag-modal-header">
          <div>
            <div class="tag-modal-title">🏷 ${esc(heading)}</div>
            ${subtitle ? `<div class="tag-modal-sub">${esc(subtitle)}</div>` : ""}
          </div>
          <button type="button" class="btn btn-ghost btn-xs" data-modal-close>✕</button>
        </div>

        <form class="tag-modal-body" id="vaani-tag-modal-form">
          <div class="field">
            <label>New or comma-separated tags</label>
            <input
              type="text"
              id="vaani-tag-modal-input"
              placeholder="e.g. Kids, Sleep, Carnatic, Workout"
              autocomplete="off"
            />
          </div>

          ${
            availableSuggestions.length > 0
              ? `
                <div class="field">
                  <label>Quick-pick existing tags (click to select)</label>
                  <div class="tag-picker-grid">
                    ${availableSuggestions
                      .map(
                        (t) => `
                        <button
                          type="button"
                          class="tag-pick-chip"
                          data-pick-tag="${esc(t.name)}"
                        >#${esc(t.name)}${typeof t.item_count === "number" ? ` <span class="tag-pick-count">${t.item_count}</span>` : ""}</button>
                      `
                      )
                      .join("")}
                  </div>
                </div>
              `
              : ""
          }

          ${
            currentTags.length > 0
              ? `
                <div class="field-hint">
                  Already tagged: ${currentTags.map((t) => `<code>#${esc(t)}</code>`).join(" ")}
                </div>
              `
              : ""
          }

          <div class="tag-modal-footer">
            <button type="button" class="btn btn-ghost btn-sm" data-modal-close>Cancel</button>
            <button type="submit" class="btn btn-primary btn-sm">✓ Save Tags</button>
          </div>
        </form>
      </div>
    `;

    function cleanup(result) {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
      resolve(result);
    }

    function onKey(ev) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        cleanup(null);
      }
    }

    backdrop.addEventListener("click", (ev) => {
      if (ev.target === backdrop || ev.target.closest("[data-modal-close]")) {
        cleanup(null);
        return;
      }
      const chip = ev.target.closest("[data-pick-tag]");
      if (chip) {
        const name = chip.dataset.pickTag;
        if (picked.has(name)) {
          picked.delete(name);
          chip.classList.remove("selected");
        } else {
          picked.add(name);
          chip.classList.add("selected");
        }
      }
    });

    backdrop.querySelector("#vaani-tag-modal-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const typed = parseTagInput(backdrop.querySelector("#vaani-tag-modal-input")?.value || "");
      const combined = parseTagInput([...Array.from(picked), ...typed]);
      if (combined.length === 0) {
        toast("Enter or pick at least one tag", "error");
        return;
      }
      cleanup(combined);
    });

    document.addEventListener("keydown", onKey);
    document.body.appendChild(backdrop);
    setTimeout(() => {
      backdrop.querySelector("#vaani-tag-modal-input")?.focus();
    }, 20);
  });
}
