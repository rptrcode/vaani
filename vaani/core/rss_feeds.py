"""RSS/Atom feed fetcher and Alexa TTS formatter for vaani.

Uses Python 3 standard library only.
"""

from __future__ import annotations

import html
import json
import math
import random
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

DEFAULT_FEEDS = [
    "https://www.snexplores.org/feed",
    "https://www.sciencejournalforkids.org/feed/",
]

USER_AGENT = "vaani/2.0 (+https://www.home-assistant.io)"

INTRO_TEXT = "Here is your kids science news."
OUTRO_TEXT = "That is all for today's science news. Stay curious!"
FALLBACK_MESSAGE = (
    "Oops! I could not reach the science news right now. "
    "Let's try again in a little bit!"
)

TRANSITIONS = [
    "First up",
    "Next up",
    "Here is another cool story",
    "Also in science news",
    "And finally",
]


@dataclass(frozen=True)
class NewsItem:
    title: str
    summary: str
    link: str
    source: str

    @property
    def item_id(self) -> str:
        return self.link or self.title


def clean_text_for_tts(raw_text: str) -> str:
    """Strip HTML, boilerplate, and characters that can break Alexa TTS/SSML."""
    if not raw_text:
        return ""

    # Unescape HTML entities first (handles double-encoded feeds too)
    text = html.unescape(html.unescape(raw_text))

    # Remove HTML tags
    text = re.sub(r"<[^>]+>", " ", text)

    # Remove raw URLs
    text = re.sub(r"https?://\S+", "", text)

    # Collapse whitespace before matching end-of-string boilerplate
    text = re.sub(r"\s+", " ", text).strip()

    # Remove common WordPress / RSS boilerplate tails
    boilerplate_patterns = [
        r"The post .*? appeared first on .*?\.?\s*$",
        r"Continue reading.*$",
        r"Read more\.?\s*$",
        r"\[\s*(?:\.\.\.|…)\s*\]",
    ]
    for pattern in boilerplate_patterns:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE | re.DOTALL)

    # Replace symbols that can trip up Alexa SSML or sound awkward
    text = text.replace("&", " and ")
    text = text.replace("<", "").replace(">", "")
    text = text.replace('"', "").replace("“", "").replace("”", "")
    text = text.replace("’", "'").replace("‘", "'")
    text = text.replace("—", ", ").replace("–", ", ")

    # Collapse whitespace and remove stray spaces before punctuation
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return text


def shorten_to_sentences(text: str, max_chars: int) -> str:
    """Trim text to fit within max_chars, preferring whole sentence boundaries."""
    if len(text) <= max_chars:
        return text

    sentences = re.split(r"(?<=[.!?])\s+", text)
    selected: list[str] = []
    total = 0
    for sentence in sentences:
        if not sentence:
            continue
        candidate_len = total + (1 if selected else 0) + len(sentence)
        if candidate_len <= max_chars:
            selected.append(sentence)
            total = candidate_len
        else:
            break

    if selected:
        return " ".join(selected)

    truncated = text[: max(0, max_chars - 1)].rsplit(" ", 1)[0].rstrip(",;:- ")
    if truncated and truncated[-1] not in ".!?":
        truncated += "."
    return truncated


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _child_text(element: ET.Element, names: Iterable[str]) -> str:
    name_set = {n.lower() for n in names}
    for child in element:
        if _local_name(child.tag) in name_set:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _is_low_quality_summary(text: str) -> bool:
    """Detect non-story RSS summaries like teacher-resource checklists or nav menus."""
    cleaned = text.strip()
    if len(cleaned) < 25:
        return True
    # Science Journal for Kids teacher-resource bullet lists
    if cleaned.startswith("+") or "+ Audio version of article" in cleaned:
        return True
    # Website navigation-bar boilerplate (e.g. NASA APOD RSS excerpts)
    nav_markers = (
        "Archive Submissions Index Search Calendar RSS",
        "Curated links to ",
    )
    if any(marker.lower() in cleaned.lower() for marker in nav_markers):
        return True
    return False


def _extract_best_summary(description: str, encoded: str) -> str:
    """Choose the best clean story summary from RSS description/content:encoded."""
    for candidate in (description, encoded):
        text = clean_text_for_tts(candidate)
        if not text:
            continue
        # If content:encoded contains an "Abstract ..." section, jump straight to it
        abstract_match = re.search(r"\bAbstract\s+(.+)", text)
        if abstract_match:
            text = abstract_match.group(1).strip()
        if not _is_low_quality_summary(text):
            return text
    return ""


def parse_feed_xml(xml_bytes: bytes, source_url: str = "") -> list[NewsItem]:
    """Parse RSS 2.0 or Atom XML bytes into a list of NewsItems."""
    root = ET.fromstring(xml_bytes)
    root_name = _local_name(root.tag)
    items: list[NewsItem] = []

    if root_name == "rss" or any(_local_name(c.tag) == "channel" for c in root):
        channel = next(
            (c for c in root if _local_name(c.tag) == "channel"),
            root,
        )
        source_title = clean_text_for_tts(_child_text(channel, ["title"])) or source_url
        for elem in channel:
            if _local_name(elem.tag) != "item":
                continue
            title = clean_text_for_tts(_child_text(elem, ["title"]))
            raw_desc = _child_text(elem, ["description", "summary"])
            raw_encoded = _child_text(elem, ["encoded"])
            summary = _extract_best_summary(raw_desc, raw_encoded)
            link = _child_text(elem, ["link", "guid"])
            if title and summary:
                items.append(
                    NewsItem(
                        title=title,
                        summary=summary,
                        link=link,
                        source=source_title,
                    )
                )
    elif root_name == "feed":
        source_title = clean_text_for_tts(_child_text(root, ["title"])) or source_url
        for elem in root:
            if _local_name(elem.tag) != "entry":
                continue
            title = clean_text_for_tts(_child_text(elem, ["title"]))
            raw_summary = _child_text(elem, ["summary"])
            raw_content = _child_text(elem, ["content"])
            summary = _extract_best_summary(raw_summary, raw_content)
            link = ""
            for child in elem:
                if _local_name(child.tag) == "link":
                    href = child.attrib.get("href", "").strip()
                    if href:
                        link = href
                        break
            if not link:
                link = _child_text(elem, ["id"])
            if title and summary:
                items.append(
                    NewsItem(
                        title=title,
                        summary=summary,
                        link=link,
                        source=source_title,
                    )
                )

    return items


def fetch_feed(url: str, timeout: int = 10) -> list[NewsItem]:
    """Download and parse a single RSS/Atom feed."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        xml_bytes = resp.read()
    return parse_feed_xml(xml_bytes, source_url=url)


def load_config(config_path: Path | None) -> dict[str, Any]:
    """Load optional JSON configuration file."""
    if not config_path or not config_path.exists():
        return {}
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def load_state(history_path: Path | None) -> dict[str, Any]:
    """Load persisted playback state (seen story IDs + announcement rotation)."""
    default_state: dict[str, Any] = {
        "seen_stories": [],
        "announcement_index": 0,
        "last_announcement": "",
    }
    if not history_path or not history_path.exists():
        return default_state
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        # Backward compatibility with older list-only history files
        if isinstance(data, list):
            default_state["seen_stories"] = [str(x) for x in data]
            return default_state
        if isinstance(data, dict):
            return {
                "seen_stories": [str(x) for x in data.get("seen_stories", [])],
                "announcement_index": int(data.get("announcement_index", 0)),
                "last_announcement": str(data.get("last_announcement", "")),
            }
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        pass
    return default_state


def save_state(
    history_path: Path | None,
    state: dict[str, Any],
    max_entries: int = 50,
) -> None:
    if not history_path:
        return
    try:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        seen_stories = list(dict.fromkeys(state.get("seen_stories", [])))[-max_entries:]
        payload = {
            "seen_stories": seen_stories,
            "announcement_index": int(state.get("announcement_index", 0)),
            "last_announcement": str(state.get("last_announcement", "")),
        }
        history_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except OSError:
        # Never break playback if history file cannot be written
        pass


def select_announcement(
    pool: list[str],
    mode: str,
    state: dict[str, Any],
) -> tuple[str, int]:
    """Pick the next custom announcement from the pool and update state.

    Returns (announcement_text, estimated_delay_seconds).
    """
    cleaned_pool = [clean_text_for_tts(msg) for msg in pool if clean_text_for_tts(msg)]
    if not cleaned_pool:
        return "", 0

    mode_normalized = (mode or "rotate").strip().lower()
    if mode_normalized == "random":
        last = state.get("last_announcement", "")
        candidates = [m for m in cleaned_pool if m != last] or cleaned_pool
        chosen = random.choice(candidates)
        state["last_announcement"] = chosen
    else:
        idx = int(state.get("announcement_index", 0)) % len(cleaned_pool)
        chosen = cleaned_pool[idx]
        state["announcement_index"] = (idx + 1) % len(cleaned_pool)
        state["last_announcement"] = chosen

    # Estimate Alexa chime (~3-4s) + speaking duration (~0.6s/word)
    word_count = len(chosen.split())
    delay_seconds = max(5, math.ceil(word_count * 0.6 + 4))
    return chosen, delay_seconds


def select_stories(
    items: list[NewsItem],
    count: int,
    seen_ids: list[str],
) -> list[NewsItem]:
    """Pick up to `count` stories, prioritizing ones not recently played."""
    seen_set = set(seen_ids)
    unique_items: list[NewsItem] = []
    seen_titles: set[str] = set()
    for item in items:
        key = item.title.lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        unique_items.append(item)

    unseen = [item for item in unique_items if item.item_id not in seen_set]
    previously_seen = [item for item in unique_items if item.item_id in seen_set]

    ordered = unseen + previously_seen
    return ordered[: max(1, count)]


def _ensure_punctuation(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    if text[-1] not in ".!?":
        return text + "."
    return text


def format_story_segments(
    stories: list[NewsItem],
    max_chars: int = 1400,
    intro: str = INTRO_TEXT,
    outro: str = OUTRO_TEXT,
) -> list[str]:
    """Build per-story spoken segments (with intro on the first story)."""
    if not stories:
        return [FALLBACK_MESSAGE]

    intro_clean = intro.strip()
    outro_clean = outro.strip()
    overhead = len(intro_clean) + len(outro_clean) + 2
    available_for_stories = max(200, max_chars - overhead)
    per_story_budget = max(120, available_for_stories // len(stories))

    segments: list[str] = []
    for idx, story in enumerate(stories):
        if len(stories) > 1 and idx == len(stories) - 1:
            transition = "And finally"
        else:
            transition = TRANSITIONS[min(idx, len(TRANSITIONS) - 2)]

        title = _ensure_punctuation(story.title)
        prefix = f"{transition}: {title}"

        summary = story.summary
        if summary and summary.lower().startswith(story.title.lower()):
            summary = summary[len(story.title) :].lstrip(" .:-")

        remaining = per_story_budget - len(prefix) - 1
        if summary and remaining >= 40:
            short_summary = _ensure_punctuation(shorten_to_sentences(summary, remaining))
            segment = f"{prefix} {short_summary}"
        else:
            segment = shorten_to_sentences(prefix, per_story_budget)

        if idx == 0 and intro_clean:
            segment = f"{intro_clean} {segment}"
        segments.append(segment.strip())

    return segments


def format_briefing(
    stories: list[NewsItem],
    max_chars: int = 1400,
    intro: str = INTRO_TEXT,
    outro: str = OUTRO_TEXT,
) -> str:
    """Build a natural, Alexa-friendly spoken news briefing within max_chars."""
    if not stories:
        return FALLBACK_MESSAGE

    segments = format_story_segments(
        stories,
        max_chars=max_chars,
        intro=intro,
        outro=outro,
    )
    outro_clean = outro.strip()
    if outro_clean:
        segments.append(outro_clean)

    full_text = " ".join(s.strip() for s in segments if s.strip())
    if len(full_text) > max_chars:
        full_text = shorten_to_sentences(full_text, max_chars)

    return full_text


def gather_news(
    feeds: list[str],
    stories_count: int = 3,
    max_chars: int = 1400,
    timeout: int = 10,
    history_path: Path | None = None,
    intro_text: str = INTRO_TEXT,
    outro_text: str = OUTRO_TEXT,
    announcement_pool: list[str] | None = None,
    announcement_mode: str = "rotate",
) -> dict[str, Any]:
    """Fetch feeds, select fresh stories & next announcement, update state."""
    state = load_state(history_path)
    announcement, announcement_delay = select_announcement(
        pool=announcement_pool or [],
        mode=announcement_mode,
        state=state,
    )

    all_items: list[NewsItem] = []
    errors: list[str] = []

    for feed_url in feeds:
        try:
            items = fetch_feed(feed_url, timeout=timeout)
            all_items.extend(items)
        except (urllib.error.URLError, TimeoutError, ET.ParseError, OSError) as exc:
            errors.append(f"{feed_url}: {exc}")

    if not all_items:
        save_state(history_path, state)
        return {
            "status": "error",
            "story_count": 0,
            "titles": [],
            "announcement": announcement,
            "announcement_delay_seconds": announcement_delay,
            "message": FALLBACK_MESSAGE,
            "errors": errors,
        }

    chosen = select_stories(
        all_items,
        count=stories_count,
        seen_ids=state.get("seen_stories", []),
    )
    message = format_briefing(
        chosen,
        max_chars=max_chars,
        intro=intro_text,
        outro=outro_text,
    )

    state["seen_stories"] = state.get("seen_stories", []) + [s.item_id for s in chosen]
    save_state(history_path, state)

    return {
        "status": "ok",
        "story_count": len(chosen),
        "titles": [story.title for story in chosen],
        "announcement": announcement,
        "announcement_delay_seconds": announcement_delay,
        "message": message,
        "errors": errors,
    }
