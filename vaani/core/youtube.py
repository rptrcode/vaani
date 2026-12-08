#!/usr/bin/env python3
"""YouTube / URL MP3 extractor and uploader-grouped local cache using yt-dlp.

Stores extracted MP3 files under::

    <cache_dir>/<Uploader>/<Title> [<video_id>].mp3

Default ``cache_dir`` is ``~/Music/yt-dlp``. Cache lookups match recursively by
``[<video_id>].mp3`` so previously extracted tracks play immediately without
hitting the network.
"""

from __future__ import annotations

import json
import logging
import random
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

LOG = logging.getLogger(__name__)

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
FILENAME_ID_RE = re.compile(r"^(?P<title>.+?)\s*\[(?P<vid>[A-Za-z0-9_-]{6,64})\]$")
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


@dataclass
class MediaEntry:
    url: str
    video_id: str | None
    title: str
    uploader: str | None = None
    duration_seconds: float | None = None
    cached_path: Path | None = None


@dataclass
class ResolvedAudioTrack:
    path: Path
    title: str
    uploader: str | None
    video_id: str | None
    from_cache: bool
    source_url: str


@dataclass
class CachedTrack:
    path: Path
    title: str
    uploader: str
    video_id: str | None
    size_bytes: int


def is_url(value: str) -> bool:
    """Return True if ``value`` looks like an http:// or https:// URL."""
    parsed = urlparse(str(value or "").strip())
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def extract_youtube_video_id(url: str) -> str | None:
    """Extract a YouTube video ID from common watch/short/youtu.be/live URLs."""
    parsed = urlparse(str(url or "").strip())
    host = parsed.netloc.lower().split(":")[0]
    if host not in YOUTUBE_HOSTS:
        return None

    candidate: str | None = None
    if host in {"youtu.be", "www.youtu.be"}:
        parts = [p for p in parsed.path.split("/") if p]
        if parts:
            candidate = parts[0]
    else:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            candidate = qs["v"][0]
        else:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live", "v"}:
                candidate = parts[1]

    if candidate and VIDEO_ID_RE.match(candidate):
        return candidate
    return None


def resolve_cache_dir(
    yt_cfg: dict[str, Any] | None,
    *,
    repo_root: Path | None = None,
    save_to_override: str | None = None,
) -> Path:
    """Resolve the MP3 cache root directory (default: ``~/Music/yt-dlp``)."""
    raw = (
        str(save_to_override).strip()
        if save_to_override
        else str((yt_cfg or {}).get("cache_dir", "~/Music/yt-dlp") or "~/Music/yt-dlp").strip()
    )
    path = Path(raw).expanduser()
    if not path.is_absolute() and repo_root is not None:
        path = (repo_root / path).resolve()
    else:
        path = path.resolve()
    return path


def find_cached_mp3(cache_dir: Path, video_id: str | None) -> Path | None:
    """Recursively find a cached ``*[<video_id>].mp3`` inside ``cache_dir``."""
    if not video_id or not cache_dir.exists():
        return None
    suffix = f"[{video_id}].mp3"
    matches: list[Path] = []
    for candidate in cache_dir.rglob("*.mp3"):
        if candidate.is_file() and candidate.name.endswith(suffix):
            matches.append(candidate)
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def parse_cached_track(path: Path, cache_dir: Path) -> CachedTrack:
    """Build a ``CachedTrack`` from a cached MP3 file path."""
    stem = path.stem.strip()
    match = FILENAME_ID_RE.match(stem)
    if match:
        title = match.group("title").strip()
        video_id: str | None = match.group("vid").strip()
    else:
        title = stem
        video_id = None
    uploader = path.parent.name if path.parent != cache_dir else "Unknown"
    try:
        size_bytes = path.stat().st_size
    except OSError:
        size_bytes = 0
    return CachedTrack(
        path=path.resolve(),
        title=title,
        uploader=uploader,
        video_id=video_id,
        size_bytes=size_bytes,
    )


def list_cached_tracks(
    cache_dir: Path,
    *,
    query: str | None = None,
    uploader: str | None = None,
) -> list[CachedTrack]:
    """List cached MP3 tracks under ``cache_dir`` sorted deterministically by uploader & title."""
    if not cache_dir.exists():
        return []
    q_norm = str(query or "").strip().lower()
    u_norm = str(uploader or "").strip().lower()

    tracks: list[CachedTrack] = []
    for candidate in cache_dir.rglob("*.mp3"):
        if not candidate.is_file():
            continue
        track = parse_cached_track(candidate, cache_dir)
        if u_norm and u_norm not in track.uploader.lower():
            continue
        if q_norm:
            haystack = f"{track.title} {track.uploader} {track.video_id or ''}".lower()
            if q_norm not in haystack:
                continue
        tracks.append(track)

    tracks.sort(key=lambda t: (t.uploader.lower(), t.title.lower(), str(t.path)))
    return tracks


def pick_random_cached_track(
    tracks: list[CachedTrack],
    *,
    last_path: str | None = None,
    rng: Any = random,
) -> CachedTrack:
    """Pick a random cached track, avoiding an immediate repeat when >= 2 tracks exist."""
    if not tracks:
        raise RuntimeError(
            "No cached MP3 tracks found matching your criteria. "
            "Download one first with `echo-player play-audio <youtube_url>`."
        )
    if len(tracks) == 1:
        return tracks[0]
    candidates = (
        [t for t in tracks if str(t.path) != str(last_path)]
        if last_path
        else tracks
    )
    return rng.choice(candidates or tracks)


def _require_yt_dlp(which_fn: Callable[[str], str | None] = shutil.which) -> None:
    if which_fn("yt-dlp") is None:
        raise RuntimeError(
            "`yt-dlp` is not installed or not in PATH. Install it to stream YouTube URLs."
        )


def _terminate_proc(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass


def _run_cancellable(
    cmd: list[str],
    *,
    timeout: float,
    popen_fn: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
    stop_event_fn: Callable[[], bool] | None = None,
) -> tuple[int, str, str, bool]:
    """Run a command with timeout and optional stop-event cancellation."""
    proc = popen_fn(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = monotonic_fn() + max(5.0, float(timeout))
    try:
        while True:
            if stop_event_fn is not None and stop_event_fn():
                _terminate_proc(proc)
                return -1, "", "", True
            remaining = deadline - monotonic_fn()
            if remaining <= 0:
                _terminate_proc(proc)
                raise RuntimeError(f"Command timed out after {timeout:.0f}s: {cmd[0]}")
            try:
                stdout, stderr = proc.communicate(timeout=min(0.25, remaining))
                return proc.returncode or 0, stdout or "", stderr or "", False
            except subprocess.TimeoutExpired:
                continue
    except KeyboardInterrupt:
        _terminate_proc(proc)
        return -1, "", "", True
    finally:
        if proc.poll() is None:
            _terminate_proc(proc)


def _entry_from_json(
    data: dict[str, Any],
    fallback_url: str,
    cache_dir: Path,
) -> MediaEntry:
    vid = str(data.get("id") or "").strip() or None
    raw_url = str(data.get("webpage_url") or data.get("url") or fallback_url).strip()
    if raw_url and not is_url(raw_url) and vid:
        raw_url = f"https://www.youtube.com/watch?v={vid}"
    if not vid:
        vid = extract_youtube_video_id(raw_url)
    title = str(data.get("title") or vid or raw_url).strip()
    uploader = str(data.get("uploader") or data.get("channel") or "").strip() or None
    dur_raw = data.get("duration")
    try:
        duration = float(dur_raw) if dur_raw is not None else None
    except (TypeError, ValueError):
        duration = None
    cached = find_cached_mp3(cache_dir, vid)
    if cached and not uploader and cached.parent != cache_dir:
        uploader = cached.parent.name
    return MediaEntry(
        url=raw_url,
        video_id=vid,
        title=title,
        uploader=uploader,
        duration_seconds=duration,
        cached_path=cached,
    )


def resolve_url_entries(
    url: str,
    cache_dir: Path,
    *,
    allow_playlist: bool = False,
    fetch_metadata_on_cache_hit: bool = False,
    timeout: float = 60.0,
    popen_fn: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
    which_fn: Callable[[str], str | None] = shutil.which,
    stop_event_fn: Callable[[], bool] | None = None,
) -> list[MediaEntry]:
    """Resolve a URL into one or more ``MediaEntry`` items without downloading audio."""
    # Instant offline cache hit for single-video URLs
    if not allow_playlist and not fetch_metadata_on_cache_hit:
        vid = extract_youtube_video_id(url)
        cached = find_cached_mp3(cache_dir, vid)
        if cached is not None:
            uploader = cached.parent.name if cached.parent != cache_dir else None
            return [
                MediaEntry(
                    url=url,
                    video_id=vid,
                    title=cached.stem,
                    uploader=uploader,
                    duration_seconds=None,
                    cached_path=cached,
                )
            ]

    _require_yt_dlp(which_fn=which_fn)
    cmd = ["yt-dlp", "--dump-single-json", "--no-download", "--no-warnings"]
    if allow_playlist:
        cmd.append("--flat-playlist")
    else:
        cmd.append("--no-playlist")
    cmd.append(url)

    rc, stdout, stderr, stopped = _run_cancellable(
        cmd,
        timeout=timeout,
        popen_fn=popen_fn,
        sleep_fn=sleep_fn,
        monotonic_fn=monotonic_fn,
        stop_event_fn=stop_event_fn,
    )
    if stopped:
        return []
    if rc != 0:
        detail = (stderr or stdout).strip()
        raise RuntimeError(f"yt-dlp metadata lookup failed: {detail or f'exit {rc}'}")

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Could not parse yt-dlp metadata JSON: {exc}") from exc

    if isinstance(payload, dict) and isinstance(payload.get("entries"), list):
        entries: list[MediaEntry] = []
        for item in payload["entries"]:
            if not isinstance(item, dict):
                continue
            entries.append(_entry_from_json(item, fallback_url=url, cache_dir=cache_dir))
        if not entries:
            raise RuntimeError(f"No playable entries found in playlist: {url}")
        return entries

    if isinstance(payload, dict):
        return [_entry_from_json(payload, fallback_url=url, cache_dir=cache_dir)]

    raise RuntimeError(f"Unexpected yt-dlp metadata response for {url}")


def fetch_or_get_cached_mp3(
    entry: MediaEntry,
    cache_dir: Path,
    *,
    audio_quality: str = "0",
    embed_thumbnail: bool = True,
    embed_metadata: bool = True,
    timeout: float = 300.0,
    popen_fn: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
    which_fn: Callable[[str], str | None] = shutil.which,
    stop_event_fn: Callable[[], bool] | None = None,
) -> ResolvedAudioTrack | None:
    """Return cached MP3 for ``entry`` or extract MP3 via ``yt-dlp`` grouped by uploader.

    Returns ``None`` if cancelled early via ``stop_event_fn``.
    """
    vid = entry.video_id or extract_youtube_video_id(entry.url)
    cached = entry.cached_path or find_cached_mp3(cache_dir, vid)
    if cached is not None and cached.exists():
        uploader = entry.uploader or (cached.parent.name if cached.parent != cache_dir else None)
        LOG.info("YouTube cache hit: %s", cached)
        return ResolvedAudioTrack(
            path=cached,
            title=entry.title or cached.stem,
            uploader=uploader,
            video_id=vid,
            from_cache=True,
            source_url=entry.url,
        )

    _require_yt_dlp(which_fn=which_fn)
    cache_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(
        cache_dir / "%(uploader,channel|Unknown)s" / "%(title).100s [%(id)s].%(ext)s"
    )
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "-x",
        "--audio-format",
        "mp3",
        "--audio-quality",
        str(audio_quality),
    ]
    if embed_thumbnail:
        cmd.extend(["--embed-thumbnail", "--convert-thumbnails", "jpg"])
    if embed_metadata:
        cmd.append("--embed-metadata")
    cmd.extend(
        [
            "--no-progress",
            "--no-warnings",
            "--print",
            "after_move:filepath",
            "-o",
            output_template,
            entry.url,
        ]
    )
    LOG.info("Extracting MP3 via yt-dlp: %s -> %s", entry.title or entry.url, cache_dir)
    rc, stdout, stderr, stopped = _run_cancellable(
        cmd,
        timeout=timeout,
        popen_fn=popen_fn,
        sleep_fn=sleep_fn,
        monotonic_fn=monotonic_fn,
        stop_event_fn=stop_event_fn,
    )
    if stopped:
        return None
    if rc != 0:
        detail = (stderr or stdout).strip()
        raise RuntimeError(f"yt-dlp MP3 extraction failed: {detail or f'exit {rc}'}")

    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    out_path: Path | None = Path(lines[-1]).expanduser().resolve() if lines else None
    if out_path is None or not out_path.exists():
        out_path = find_cached_mp3(cache_dir, vid)
    if out_path is None or not out_path.exists():
        raise RuntimeError(
            f"yt-dlp succeeded, but could not locate extracted MP3 for {entry.url}."
        )

    uploader = entry.uploader or (out_path.parent.name if out_path.parent != cache_dir else None)
    return ResolvedAudioTrack(
        path=out_path,
        title=entry.title or out_path.stem,
        uploader=uploader,
        video_id=vid,
        from_cache=False,
        source_url=entry.url,
    )


def prune_cache(cache_dir: Path, max_files: int | None) -> int:
    """If ``max_files`` is set, remove oldest cached MP3s exceeding the limit."""
    if max_files is None or int(max_files) <= 0 or not cache_dir.exists():
        return 0
    limit = int(max_files)
    files = [p for p in cache_dir.rglob("*.mp3") if p.is_file()]
    if len(files) <= limit:
        return 0
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for stale in files[limit:]:
        try:
            stale.unlink()
            removed += 1
            parent = stale.parent
            if parent != cache_dir and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
    return removed
