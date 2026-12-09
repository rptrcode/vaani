"""Local audio file browsing, upload handling, Bluetooth discovery, and log inspection."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from vaani.core import audio_backend as audio_mod
from vaani.core import home_assistant as ha_mod
from vaani.db import Database
from vaani.services.config_service import ConfigService

AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".flac",
    ".aac",
    ".opus",
    ".wma",
    ".webm",
}

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


class LocalService:
    """Service powering the Local File Playback & Global Settings view."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        data_dir: Path,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.data_dir = Path(data_dir).resolve()
        self.uploads_dir = (self.data_dir / "uploads").resolve()
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

    def seed_default_dirs(self) -> None:
        candidates: list[tuple[str, Path]] = [
            ("Uploaded Audio", self.uploads_dir),
        ]
        home = Path.home()
        for label, rel in [
            ("Music", home / "Music"),
            ("YouTube Cache", home / "Music" / "yt-dlp"),
            ("Downloads", home / "Downloads"),
        ]:
            if rel.exists() and rel.is_dir():
                candidates.append((label, rel))
        self.db.seed_default_local_dirs(candidates)

    def browse_directory(
        self,
        path_str: str | None = None,
        *,
        query: str | None = None,
        tag: str | None = None,
        probe_durations: bool = False,
    ) -> dict[str, Any]:
        if path_str and path_str.strip():
            target = Path(path_str).expanduser().resolve()
        else:
            dirs = self.db.list_local_dirs()
            target = Path(dirs[0]["path"]) if dirs else self.uploads_dir

        if not target.exists():
            raise FileNotFoundError(f"Directory does not exist: {target}")
        if not target.is_dir():
            raise ValueError(f"Path is not a directory: {target}")

        q_norm = str(query or "").strip().lower()
        subfolders: list[dict[str, Any]] = []
        audio_files: list[dict[str, Any]] = []

        try:
            entries = sorted(
                target.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
        except PermissionError as exc:
            raise PermissionError(f"Permission denied browsing {target}") from exc

        for entry in entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    if q_norm and q_norm not in entry.name.lower():
                        continue
                    subfolders.append({"name": entry.name, "path": str(entry.resolve())})
                elif entry.is_file() and entry.suffix.lower() in AUDIO_EXTENSIONS:
                    if q_norm and q_norm not in entry.name.lower():
                        continue
                    stat = entry.stat()
                    dur = (
                        audio_mod.probe_audio_duration(entry)
                        if probe_durations and len(audio_files) < 25
                        else None
                    )
                    is_upload = False
                    try:
                        entry.resolve().relative_to(self.uploads_dir)
                        is_upload = True
                    except ValueError:
                        is_upload = False
                    audio_files.append(
                        {
                            "source_type": "local",
                            "name": entry.name,
                            "stem": entry.stem,
                            "path": str(entry.resolve()),
                            "extension": entry.suffix.lower(),
                            "size_bytes": stat.st_size,
                            "size_label": ha_mod.format_size_mb(stat.st_size),
                            "duration_seconds": dur,
                            "duration_label": audio_mod.format_duration(dur) if dur is not None else "",
                            "deletable": is_upload,
                        }
                    )
            except OSError:
                continue

        self.db.enrich_media_items(audio_files, default_source_type="local")
        tag_norm = " ".join(str(tag or "").strip().split()).lower()
        if tag_norm:
            audio_files = [
                f
                for f in audio_files
                if any(tg["name"].lower() == tag_norm for tg in f.get("tags", []))
            ]

        parent = str(target.parent) if target.parent != target else None
        return {
            "current_path": str(target),
            "parent_path": parent,
            "uploads_dir": str(self.uploads_dir),
            "directories": subfolders,
            "files": audio_files,
            "file_count": len(audio_files),
            "dir_count": len(subfolders),
        }

    def save_uploaded_file(self, filename: str, content: bytes) -> dict[str, Any]:
        orig_name = Path(filename or "audio.mp3").name
        ext = Path(orig_name).suffix.lower()
        if ext not in AUDIO_EXTENSIONS:
            raise ValueError(
                f"Unsupported audio format '{ext or 'none'}'. "
                f"Supported: {', '.join(sorted(AUDIO_EXTENSIONS))}"
            )
        clean_stem = SAFE_FILENAME_RE.sub("_", Path(orig_name).stem).strip(" ._") or "upload"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        dest = self.uploads_dir / f"{clean_stem}{ext}"
        counter = 1
        while dest.exists():
            dest = self.uploads_dir / f"{clean_stem}_{counter}{ext}"
            counter += 1
        dest.write_bytes(content)
        dur = audio_mod.probe_audio_duration(dest)
        return {
            "name": dest.name,
            "stem": dest.stem,
            "path": str(dest.resolve()),
            "size_bytes": len(content),
            "size_label": ha_mod.format_size_mb(len(content)),
            "duration_seconds": dur,
            "duration_label": audio_mod.format_duration(dur),
        }

    def delete_uploaded_file(self, file_path: str) -> bool:
        target = Path(file_path).expanduser().resolve()
        try:
            target.relative_to(self.uploads_dir)
        except ValueError as exc:
            raise ValueError(
                f"Only files inside the uploads directory ({self.uploads_dir}) can be deleted here."
            ) from exc
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"Uploaded file not found: {target}")
        target.unlink()
        self.db.delete_media_item_by_path(str(target))
        return True

    def dry_run_local_file(
        self,
        file_path: str,
        *,
        mac_override: str | None = None,
        disconnect_after: bool | None = None,
        volume_level: float | None = None,
        sink_volume_percent: int | None = None,
        chimes_before: int = 0,
        chimes_after: int = 0,
        sound: str | None = None,
    ) -> dict[str, Any]:
        return ha_mod.play_audio_file(
            config_path=self.config_service.config_path,
            audio_file=file_path,
            dry_run=True,
            mac_override=mac_override or None,
            disconnect_after=disconnect_after,
            volume_level=volume_level,
            sink_volume_percent=sink_volume_percent,
            chimes_before=chimes_before,
            chimes_after=chimes_after,
            sound=sound or None,
        )

    def list_bluetooth_devices(self) -> dict[str, Any]:
        try:
            devices = audio_mod.list_paired_bluetooth_devices()
            return {
                "ok": True,
                "devices": [{"mac": d.mac, "name": d.name} for d in devices],
                "error": "",
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "devices": [],
                "error": str(exc),
            }

    def read_log_tail(self, log_key: str = "service", lines: int = 120) -> dict[str, Any]:
        paths = ha_mod.data_paths(self.data_dir)
        log_map = {
            "service": paths["log"],
            "player": paths["log"],
            "webui": paths["log"],
            "legacy_player": paths["legacy_player_log"],
            "audio": paths["legacy_audio_log"],
        }
        target = log_map.get(log_key, paths["log"])
        clamped = max(10, min(500, int(lines)))
        if not target.exists():
            return {"log": log_key, "path": str(target), "lines": []}
        raw_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        return {
            "log": log_key,
            "path": str(target),
            "lines": raw_lines[-clamped:],
        }
