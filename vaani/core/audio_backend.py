#!/usr/bin/env python3
"""Pluggable long-form audio playback backends for Amazon Echo.

Currently implemented:
  - ``bluetooth`` (Option 1): Pairs/connects to the Echo over local Linux
    Bluetooth (``bluetoothctl``) and streams any duration MP3/WAV/M4A/OGG
    directly to the Echo's PipeWire/PulseAudio A2DP sink via
    ``ffmpeg | paplay`` without hijacking the host's default speakers.

Planned future backends (same ``AudioBackend`` interface):
  - ``mymedia`` / ``plex`` (Option 2): Triggered via ``alexa_devices.send_text_command``.
  - ``alexa_skill`` (Option 3): Private Alexa AudioPlayer skill over HTTPS.
"""

from __future__ import annotations

import logging
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

LOG = logging.getLogger(__name__)

MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$")
DEVICE_LINE_RE = re.compile(r"^Device\s+([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\s+(.+)$")

PCM_SAMPLE_RATE = 48000
PCM_CHANNELS = 2
PCM_FORMAT = "s16le"


@dataclass
class BluetoothDevice:
    mac: str
    name: str


@dataclass
class AudioPlaybackResult:
    backend: str
    source: str
    duration_seconds: float | None
    device: str
    sink: str | None = None
    connected_by_us: bool = False
    disconnected_after: bool = False
    stopped_early: bool = False


def normalize_mac(mac: str) -> str:
    """Validate and uppercase a Bluetooth MAC address (XX:XX:XX:XX:XX:XX)."""
    cleaned = str(mac or "").strip().upper().replace("-", ":")
    if not MAC_RE.match(cleaned):
        raise RuntimeError(
            f"Invalid Bluetooth MAC address: {mac!r}. "
            "Expected format like 'AA:BB:CC:DD:EE:FF' "
            "(scan paired devices in the WebUI or run `bluetoothctl devices`)."
        )
    return cleaned


def format_duration(seconds: float | None) -> str:
    """Format seconds into human-readable duration (e.g. '15m 02s', '1h 05m 10s')."""
    if seconds is None or seconds < 0:
        return "unknown"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {mins:02d}m {secs:02d}s"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def probe_audio_duration(
    file_path: Path,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> float | None:
    """Return audio duration in seconds via ffprobe, or None if unavailable."""
    if shutil.which("ffprobe") is None:
        return None
    try:
        res = run_fn(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    raw = (res.stdout or "").strip()
    try:
        val = float(raw)
        return val if val >= 0 else None
    except ValueError:
        return None


def list_paired_bluetooth_devices(
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[BluetoothDevice]:
    """List Bluetooth devices known to ``bluetoothctl devices``."""
    if shutil.which("bluetoothctl") is None:
        raise RuntimeError("`bluetoothctl` is not installed or not in PATH.")
    res = run_fn(
        ["bluetoothctl", "devices"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"`bluetoothctl devices` failed: {detail or 'unknown error'}")
    devices: list[BluetoothDevice] = []
    for line in (res.stdout or "").splitlines():
        match = DEVICE_LINE_RE.match(line.strip())
        if match:
            devices.append(
                BluetoothDevice(mac=match.group(1).upper(), name=match.group(2).strip())
            )
    return devices


def find_bluetooth_sink_in_pactl_output(mac: str, pactl_stdout: str) -> str | None:
    """Find the PipeWire/PulseAudio sink name corresponding to ``mac``."""
    mac_token = normalize_mac(mac).replace(":", "_").lower()
    for line in pactl_stdout.splitlines():
        parts = line.strip().split("\t")
        if len(parts) < 2:
            parts = line.strip().split()
        if len(parts) >= 2:
            sink_name = parts[1].strip()
            if mac_token in sink_name.lower():
                return sink_name
    return None


class AudioBackend:
    """Base interface for Echo long-form audio playback backends."""

    name: str = "base"

    def validate_source(self, source: str) -> Path:
        path = Path(source).expanduser().resolve()
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")
        if not path.is_file():
            raise RuntimeError(f"Audio path is not a file: {path}")
        return path

    def describe_plan(
        self,
        source: str,
        *,
        disconnect_after: bool | None = None,
        sink_volume_percent: int | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def play(
        self,
        source: str,
        *,
        disconnect_after: bool | None = None,
        sink_volume_percent: int | None = None,
        stop_event_fn: Callable[[], bool] | None = None,
        pause_event_fn: Callable[[], bool] | None = None,
    ) -> AudioPlaybackResult:
        raise NotImplementedError


class BluetoothAudioBackend(AudioBackend):
    """Stream arbitrary-length audio to an Amazon Echo over local Bluetooth."""

    name = "bluetooth"

    def __init__(
        self,
        bt_cfg: dict[str, Any],
        *,
        run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        popen_fn: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        which_fn: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.cfg = dict(bt_cfg or {})
        self.run_fn = run_fn
        self.popen_fn = popen_fn
        self.sleep_fn = sleep_fn
        self.monotonic_fn = monotonic_fn
        self.which_fn = which_fn

        raw_mac = str(self.cfg.get("mac_address", "")).strip()
        if not raw_mac:
            raise RuntimeError(
                "`audio.bluetooth.mac_address` is not configured in config.json. "
                "Run `./echo-player play-audio --list-devices` to find your Echo's MAC."
            )
        self.mac = normalize_mac(raw_mac)
        self.device_name = str(self.cfg.get("device_name", "")).strip() or self.mac
        self.auto_connect = bool(self.cfg.get("auto_connect", True))
        self.disconnect_after = bool(self.cfg.get("disconnect_after", True))
        self.connect_timeout = max(3.0, float(self.cfg.get("connect_timeout_seconds", 15)))
        self.connect_retries = max(1, int(self.cfg.get("connect_retries", 2)))
        self.sink_wait_seconds = max(1.0, float(self.cfg.get("sink_wait_seconds", 10)))
        self.post_connect_delay = max(
            0.0, float(self.cfg.get("post_connect_delay_seconds", 2.5))
        )
        self.restore_default_sink = bool(self.cfg.get("restore_default_sink", True))
        raw_vol = self.cfg.get("sink_volume_percent")
        self.sink_volume_percent: int | None = (
            max(0, min(150, int(raw_vol))) if raw_vol is not None else None
        )
        self.alexa_connect_command = str(
            self.cfg.get("alexa_connect_command", "connect bluetooth") or ""
        ).strip()
        self.alexa_connect_fn: Callable[[str], None] | None = None

    def _require_binaries(self) -> None:
        required = ("bluetoothctl", "pactl", "ffmpeg")
        missing = [cmd for cmd in required if self.which_fn(cmd) is None]
        if self.which_fn("pw-cat") is None and self.which_fn("paplay") is None:
            missing.append("pw-cat (or paplay)")
        if missing:
            raise RuntimeError(
                f"Missing required system command(s) for Bluetooth playback: {', '.join(missing)}"
            )

    def _run_cmd(
        self,
        cmd: list[str],
        timeout: float = 10.0,
    ) -> subprocess.CompletedProcess[str]:
        return self.run_fn(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def is_connected(self) -> bool:
        res = self._run_cmd(["bluetoothctl", "info", self.mac], timeout=10.0)
        if res.returncode != 0:
            return False
        for line in (res.stdout or "").splitlines():
            if line.strip().lower() == "connected: yes":
                return True
        return False

    def connect(self) -> None:
        last_err = ""
        for attempt in range(1, self.connect_retries + 1):
            LOG.info(
                "Connecting Bluetooth to %s (%s), attempt %d/%d...",
                self.device_name,
                self.mac,
                attempt,
                self.connect_retries,
            )
            res = self._run_cmd(
                ["bluetoothctl", "connect", self.mac],
                timeout=self.connect_timeout,
            )
            if res.returncode == 0 and self.is_connected():
                return
            last_err = (res.stderr or res.stdout or "").strip()
            if attempt < self.connect_retries:
                self.sleep_fn(1.5)

        # Fallback: ask Alexa to initiate the Bluetooth connection to this host
        if self.alexa_connect_fn is not None and self.alexa_connect_command:
            LOG.info(
                "Host connect failed (%s); asking Alexa via `%s`...",
                last_err or "unknown error",
                self.alexa_connect_command,
            )
            try:
                self.alexa_connect_fn(self.alexa_connect_command)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("Alexa Bluetooth connect fallback failed: %s", exc)
            else:
                deadline = self.monotonic_fn() + self.connect_timeout
                while self.monotonic_fn() < deadline:
                    if self.is_connected():
                        return
                    self.sleep_fn(0.5)

        hint = ""
        if "br-connection-refused" in last_err.lower():
            hint = (
                "\nHint: Echo Dot refused the connection (stale pairing or paired to another "
                "device). Re-pair once by saying 'Alexa, pair' and running:\n"
                f"  bluetoothctl remove {self.mac}\n"
                "  bluetoothctl --timeout 15 scan on\n"
                f"  bluetoothctl pair {self.mac} && bluetoothctl trust {self.mac} && "
                f"bluetoothctl connect {self.mac}"
            )
        raise RuntimeError(
            f"Failed to connect Bluetooth device {self.device_name} ({self.mac}): "
            f"{last_err or 'device did not report Connected: yes'}{hint}"
        )

    def disconnect(self) -> None:
        LOG.info("Disconnecting Bluetooth device %s (%s)...", self.device_name, self.mac)
        self._run_cmd(["bluetoothctl", "disconnect", self.mac], timeout=10.0)

    def get_default_sink(self) -> str | None:
        res = self._run_cmd(["pactl", "get-default-sink"], timeout=5.0)
        if res.returncode != 0:
            return None
        sink = (res.stdout or "").strip()
        return sink or None

    def set_default_sink(self, sink_name: str) -> None:
        self._run_cmd(["pactl", "set-default-sink", sink_name], timeout=5.0)

    def find_card(self) -> str | None:
        res = self._run_cmd(["pactl", "list", "short", "cards"], timeout=5.0)
        if res.returncode != 0:
            return None
        return find_bluetooth_sink_in_pactl_output(self.mac, res.stdout or "")

    def activate_a2dp_profile(self, card_name: str) -> None:
        for profile in ("a2dp-sink", "a2dp-sink-sbc", "a2dp-sink-sbc_xq"):
            res = self._run_cmd(
                ["pactl", "set-card-profile", card_name, profile],
                timeout=5.0,
            )
            if res.returncode == 0:
                LOG.info("Activated Bluetooth profile %s on %s.", profile, card_name)
                return

    def find_sink(self) -> str | None:
        res = self._run_cmd(["pactl", "list", "short", "sinks"], timeout=5.0)
        if res.returncode != 0:
            return None
        return find_bluetooth_sink_in_pactl_output(self.mac, res.stdout or "")

    def wait_for_sink(self) -> str:
        deadline = self.monotonic_fn() + self.sink_wait_seconds
        tried_profile_activation = False
        while True:
            sink = self.find_sink()
            if sink:
                return sink
            if not tried_profile_activation:
                card = self.find_card()
                if card:
                    self.activate_a2dp_profile(card)
                    tried_profile_activation = True
                    sink = self.find_sink()
                    if sink:
                        return sink
            if self.monotonic_fn() >= deadline:
                break
            self.sleep_fn(0.4)
        raise RuntimeError(
            f"Bluetooth device {self.device_name} ({self.mac}) connected, "
            f"but no PipeWire/PulseAudio sink appeared within {self.sink_wait_seconds:.0f}s."
        )

    def configure_sink(self, sink_name: str, volume_percent: int | None) -> None:
        self._run_cmd(["pactl", "set-sink-mute", sink_name, "0"], timeout=5.0)
        if volume_percent is not None:
            clamped = max(0, min(150, int(volume_percent)))
            self._run_cmd(
                ["pactl", "set-sink-volume", sink_name, f"{clamped}%"],
                timeout=5.0,
            )

    def describe_plan(
        self,
        source: str,
        *,
        disconnect_after: bool | None = None,
        sink_volume_percent: int | None = None,
    ) -> dict[str, Any]:
        path = self.validate_source(source)
        duration = probe_audio_duration(path, run_fn=self.run_fn)
        effective_disconnect = (
            self.disconnect_after if disconnect_after is None else bool(disconnect_after)
        )
        effective_sink_vol = (
            self.sink_volume_percent
            if sink_volume_percent is None
            else max(0, min(150, int(sink_volume_percent)))
        )
        return {
            "backend": self.name,
            "source": str(path),
            "duration_seconds": duration,
            "duration_label": format_duration(duration),
            "mac_address": self.mac,
            "device_name": self.device_name,
            "auto_connect": self.auto_connect,
            "disconnect_after": effective_disconnect,
            "restore_default_sink": self.restore_default_sink,
            "sink_volume_percent": effective_sink_vol,
        }

    def _signal_proc(self, proc: subprocess.Popen[Any] | None, sig: int) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.send_signal(sig)
        except Exception:  # noqa: BLE001
            pass

    def _terminate_proc(self, proc: subprocess.Popen[Any] | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            if hasattr(signal, "SIGCONT"):
                self._signal_proc(proc, signal.SIGCONT)
            proc.terminate()
            proc.wait(timeout=3.0)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
                proc.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                pass

    def _build_player_cmd(self, sink_name: str) -> tuple[str, list[str]]:
        """Build native PipeWire `pw-cat` command (or `paplay` fallback) pinned to sink_name."""
        if self.which_fn("pw-cat") is not None:
            props = (
                '{ node.dont-reconnect = true, node.dont-fallback = true, '
                'media.name = "vaani", application.name = "vaani" }'
            )
            return (
                "pw-cat",
                [
                    "pw-cat",
                    "--playback",
                    "--raw",
                    "--format=s16",
                    f"--rate={PCM_SAMPLE_RATE}",
                    f"--channels={PCM_CHANNELS}",
                    f"--target={sink_name}",
                    "-P",
                    props,
                    "-",
                ],
            )
        return (
            "paplay",
            [
                "paplay",
                f"--device={sink_name}",
                "--raw",
                f"--format={PCM_FORMAT}",
                f"--rate={PCM_SAMPLE_RATE}",
                f"--channels={PCM_CHANNELS}",
                "--client-name=vaani",
                "--stream-name=vaani",
                "--property=node.dont-reconnect=true",
                "--property=node.dont-fallback=true",
                f"--property=target.object={sink_name}",
            ],
        )

    def _stream_file_to_sink(
        self,
        file_path: Path,
        sink_name: str,
        stop_event_fn: Callable[[], bool] | None = None,
        pause_event_fn: Callable[[], bool] | None = None,
    ) -> bool:
        """Stream ``file_path`` to ``sink_name`` via ``ffmpeg | pw-cat`` (or ``paplay``).

        Returns True if stopped early via ``stop_event_fn`` or signal.
        """
        ffmpeg_cmd = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(file_path),
            "-f",
            PCM_FORMAT,
            "-acodec",
            f"pcm_{PCM_FORMAT}",
            "-ar",
            str(PCM_SAMPLE_RATE),
            "-ac",
            str(PCM_CHANNELS),
            "-",
        ]
        player_name, player_cmd = self._build_player_cmd(sink_name)

        ffmpeg_proc: subprocess.Popen[Any] | None = None
        player_proc: subprocess.Popen[Any] | None = None
        stopped_early = False

        try:
            ffmpeg_proc = self.popen_fn(
                ffmpeg_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            player_proc = self.popen_fn(
                player_cmd,
                stdin=ffmpeg_proc.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            # Let player own the read end of the pipe so ffmpeg receives SIGPIPE if player exits.
            if ffmpeg_proc.stdout is not None:
                ffmpeg_proc.stdout.close()

            is_paused = False
            while True:
                if stop_event_fn is not None and stop_event_fn():
                    stopped_early = True
                    self._terminate_proc(ffmpeg_proc)
                    self._terminate_proc(player_proc)
                    break

                if pause_event_fn is not None and hasattr(signal, "SIGSTOP"):
                    want_paused = bool(pause_event_fn())
                    if want_paused and not is_paused:
                        self._signal_proc(player_proc, signal.SIGSTOP)
                        self._signal_proc(ffmpeg_proc, signal.SIGSTOP)
                        is_paused = True
                    elif not want_paused and is_paused:
                        self._signal_proc(ffmpeg_proc, signal.SIGCONT)
                        self._signal_proc(player_proc, signal.SIGCONT)
                        is_paused = False

                player_rc = player_proc.poll()
                if player_rc is not None:
                    break

                self.sleep_fn(0.25)

            if not stopped_early:
                ffmpeg_rc = ffmpeg_proc.wait(timeout=5.0)
                player_rc = player_proc.wait(timeout=5.0)
                if ffmpeg_rc != 0:
                    err_bytes = ffmpeg_proc.stderr.read() if ffmpeg_proc.stderr else b""
                    err_text = (
                        err_bytes.decode("utf-8", errors="replace").strip()
                        if isinstance(err_bytes, bytes)
                        else str(err_bytes).strip()
                    )
                    raise RuntimeError(
                        f"ffmpeg failed decoding {file_path.name} (exit {ffmpeg_rc}): {err_text}"
                    )
                if player_rc != 0:
                    err_bytes = player_proc.stderr.read() if player_proc.stderr else b""
                    err_text = (
                        err_bytes.decode("utf-8", errors="replace").strip()
                        if isinstance(err_bytes, bytes)
                        else str(err_bytes).strip()
                    )
                    raise RuntimeError(
                        f"{player_name} failed streaming to {sink_name} (exit {player_rc}): {err_text}"
                    )
            return stopped_early
        except KeyboardInterrupt:
            self._terminate_proc(ffmpeg_proc)
            self._terminate_proc(player_proc)
            return True
        finally:
            self._terminate_proc(ffmpeg_proc)
            self._terminate_proc(player_proc)

    def play(
        self,
        source: str,
        *,
        disconnect_after: bool | None = None,
        sink_volume_percent: int | None = None,
        stop_event_fn: Callable[[], bool] | None = None,
        pause_event_fn: Callable[[], bool] | None = None,
    ) -> AudioPlaybackResult:
        self._require_binaries()
        path = self.validate_source(source)
        duration = probe_audio_duration(path, run_fn=self.run_fn)
        effective_disconnect = (
            self.disconnect_after if disconnect_after is None else bool(disconnect_after)
        )
        effective_sink_vol = (
            self.sink_volume_percent
            if sink_volume_percent is None
            else max(0, min(150, int(sink_volume_percent)))
        )

        prev_default_sink = (
            self.get_default_sink() if self.restore_default_sink else None
        )
        already_connected = self.is_connected()
        connected_by_us = False
        disconnected = False

        if not already_connected:
            if not self.auto_connect:
                raise RuntimeError(
                    f"Bluetooth device {self.device_name} ({self.mac}) is not connected "
                    "and `auto_connect` is disabled."
                )
            self.connect()
            connected_by_us = True

        sink_name: str | None = None
        stopped_early = False
        try:
            try:
                sink_name = self.wait_for_sink()
            except RuntimeError:
                if not (already_connected and self.auto_connect):
                    raise
                LOG.warning(
                    "Bluetooth %s (%s) was already connected but no audio sink appeared "
                    "(likely PipeWire restart); reconnecting...",
                    self.device_name,
                    self.mac,
                )
                try:
                    self.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                self.sleep_fn(1.0)
                self.connect()
                connected_by_us = True
                sink_name = self.wait_for_sink()

            # Prevent PipeWire/PulseAudio auto-switch from hijacking host audio
            if (
                self.restore_default_sink
                and prev_default_sink
                and prev_default_sink != sink_name
            ):
                self.set_default_sink(prev_default_sink)

            self.configure_sink(sink_name, effective_sink_vol)

            # Give Echo Dot time to finish saying "Connected to <host>" on fresh connects
            if connected_by_us and self.post_connect_delay > 0:
                self.sleep_fn(self.post_connect_delay)

            LOG.info(
                "Streaming %s (%s) to %s via sink %s",
                path.name,
                format_duration(duration),
                self.device_name,
                sink_name,
            )
            stopped_early = self._stream_file_to_sink(
                path,
                sink_name,
                stop_event_fn=stop_event_fn,
                pause_event_fn=pause_event_fn,
            )
        finally:
            if effective_disconnect:
                try:
                    self.disconnect()
                    disconnected = True
                except Exception as exc:  # noqa: BLE001
                    LOG.warning("Failed to disconnect Bluetooth device %s: %s", self.mac, exc)

        return AudioPlaybackResult(
            backend=self.name,
            source=str(path),
            duration_seconds=duration,
            device=f"{self.device_name} ({self.mac})",
            sink=sink_name,
            connected_by_us=connected_by_us,
            disconnected_after=disconnected,
            stopped_early=stopped_early,
        )


def create_audio_backend(
    cfg: dict[str, Any],
    *,
    mac_override: str | None = None,
    **kwargs: Any,
) -> AudioBackend:
    """Instantiate the configured Echo audio backend (extensible for Options 2 & 3)."""
    audio_cfg = cfg.get("audio", {}) or {}
    backend_name = str(audio_cfg.get("backend", "bluetooth") or "bluetooth").strip().lower()

    if backend_name == "bluetooth":
        bt_cfg = dict(audio_cfg.get("bluetooth", {}) or {})
        if mac_override:
            bt_cfg["mac_address"] = mac_override
        return BluetoothAudioBackend(bt_cfg, **kwargs)

    if backend_name in {"mymedia", "plex", "alexa_skill"}:
        raise NotImplementedError(
            f"Audio backend {backend_name!r} (Options 2/3) is not implemented yet. "
            "Set `audio.backend` to 'bluetooth' in config.json for local Bluetooth playback."
        )

    raise RuntimeError(
        f"Unknown audio backend {backend_name!r}. Supported: 'bluetooth' "
        "(future: 'mymedia', 'plex', 'alexa_skill')."
    )


def install_stop_flag_handlers() -> Callable[[], bool]:
    """Install SIGINT/SIGTERM handlers and return a callable checking stop state."""
    stop_requested = False

    def _handle(_signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, _handle)
    signal.signal(signal.SIGINT, _handle)
    return lambda: stop_requested
