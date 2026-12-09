"""Systemd service status, config-change tracking, and graceful restart/stop controller."""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from vaani import BRAND_NAME, SERVICE_NAME, __version__
from vaani.core import home_assistant as ha_mod

LOG = logging.getLogger(__name__)


def format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours}h {mins}m"
    if hours > 0:
        return f"{hours}h {mins}m"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"


class ServiceManager:
    """Monitors and controls the unified ``vaani`` systemd service."""

    def __init__(
        self,
        *,
        unit_name: str = f"{SERVICE_NAME}.service",
        on_reload_fn: Callable[[], None] | None = None,
        run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    ) -> None:
        self.unit_name = unit_name
        self.on_reload_fn = on_reload_fn
        self.run_fn = run_fn

        self._lock = threading.RLock()
        self._started_monotonic = time.monotonic()
        self._started_at_iso = datetime.now(timezone.utc).isoformat()
        self._config_revision = 0
        self._last_config_section = ""
        self._last_config_change_at: str | None = None
        self._pending_restart = False
        self._state_override: str | None = None  # 'restarting' | 'stopping'

    def record_config_change(self, section: str) -> None:
        """Record a WebUI config save, live-reload schedulers, and flag pending restart."""
        with self._lock:
            self._config_revision += 1
            self._last_config_section = section
            self._last_config_change_at = datetime.now(timezone.utc).isoformat()
            self._pending_restart = True
        if self.on_reload_fn is not None:
            try:
                self.on_reload_fn()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("Failed reloading schedulers after config change: %s", exc)

    def clear_pending_restart(self) -> None:
        with self._lock:
            self._pending_restart = False

    def query_systemd(self) -> dict[str, Any]:
        """Inspect ``systemctl --user show vaani.service`` if available."""
        managed_by_systemd = bool(os.environ.get("INVOCATION_ID"))
        if shutil.which("systemctl") is None:
            return {
                "available": False,
                "managed": managed_by_systemd,
                "unit": self.unit_name,
                "active_state": "standalone",
                "sub_state": "running",
                "unit_file_state": "unknown",
                "enabled_on_boot": False,
            }
        try:
            res = self.run_fn(
                [
                    "systemctl",
                    "--user",
                    "show",
                    self.unit_name,
                    "--property=LoadState,ActiveState,SubState,UnitFileState,MainPID",
                    "--no-pager",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return {
                "available": False,
                "managed": managed_by_systemd,
                "unit": self.unit_name,
                "active_state": "standalone",
                "sub_state": "running",
                "unit_file_state": "unknown",
                "enabled_on_boot": False,
            }

        if res.returncode != 0:
            return {
                "available": False,
                "managed": managed_by_systemd,
                "unit": self.unit_name,
                "active_state": "standalone",
                "sub_state": "running",
                "unit_file_state": "unknown",
                "enabled_on_boot": False,
            }

        props: dict[str, str] = {}
        for line in (res.stdout or "").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()

        load_state = props.get("LoadState", "not-found")
        active_state = props.get("ActiveState", "inactive")
        unit_file_state = props.get("UnitFileState", "disabled")
        installed = load_state == "loaded"
        return {
            "available": True,
            "installed": installed,
            "managed": managed_by_systemd or (installed and active_state == "active"),
            "unit": self.unit_name,
            "load_state": load_state,
            "active_state": active_state if installed else "standalone",
            "sub_state": props.get("SubState", "running"),
            "unit_file_state": unit_file_state,
            "enabled_on_boot": unit_file_state == "enabled",
        }

    def get_status(self) -> dict[str, Any]:
        uptime = time.monotonic() - self._started_monotonic
        sd = self.query_systemd()
        with self._lock:
            state = self._state_override or "running"
            return {
                "name": SERVICE_NAME,
                "display_name": BRAND_NAME,
                "version": __version__,
                "state": state,
                "pid": os.getpid(),
                "started_at": self._started_at_iso,
                "started_at_ist": ha_mod.format_ist_timestamp(self._started_at_iso),
                "uptime_seconds": int(uptime),
                "uptime_label": format_uptime(uptime),
                "config_revision": self._config_revision,
                "last_config_section": self._last_config_section,
                "last_config_change_at": ha_mod.format_ist_timestamp(
                    self._last_config_change_at
                )
                if self._last_config_change_at
                else None,
                "pending_restart": self._pending_restart,
                "systemd": sd,
            }

    def reload_in_place(self) -> dict[str, Any]:
        if self.on_reload_fn is not None:
            self.on_reload_fn()
        self.clear_pending_restart()
        return {
            "ok": True,
            "action": "reload",
            "message": "Reloaded configuration into running background workers.",
            "service": self.get_status(),
        }

    def trigger_restart(self, *, delay_seconds: float = 0.6) -> dict[str, Any]:
        """Restart the systemd service cleanly (or hot-reload if not systemd-managed)."""
        sd = self.query_systemd()
        if not sd.get("managed"):
            return self.reload_in_place()

        with self._lock:
            self._state_override = "restarting"
            self._pending_restart = False

        def _do_restart() -> None:
            time.sleep(max(0.2, delay_seconds))
            LOG.info("Triggering systemd user restart for %s", self.unit_name)
            try:
                subprocess.Popen(
                    ["systemctl", "--user", "restart", self.unit_name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                LOG.error("Failed to invoke systemctl restart: %s", exc)

        threading.Thread(target=_do_restart, name="vaani-restart", daemon=True).start()
        return {
            "ok": True,
            "action": "restart",
            "restarting": True,
            "message": f"Restarting {self.unit_name}… WebUI will reconnect automatically.",
            "service": self.get_status(),
        }

    def trigger_stop(self, *, delay_seconds: float = 0.6) -> dict[str, Any]:
        """Stop the systemd service cleanly (or terminate process if standalone)."""
        sd = self.query_systemd()
        with self._lock:
            self._state_override = "stopping"

        def _do_stop() -> None:
            time.sleep(max(0.2, delay_seconds))
            if sd.get("managed"):
                LOG.info("Triggering systemd user stop for %s", self.unit_name)
                try:
                    subprocess.Popen(
                        ["systemctl", "--user", "stop", self.unit_name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    return
                except OSError as exc:
                    LOG.error("Failed to invoke systemctl stop: %s", exc)
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=_do_stop, name="vaani-stop", daemon=True).start()
        return {
            "ok": True,
            "action": "stop",
            "stopping": True,
            "message": f"Stopping {self.unit_name}. Restart anytime with `./vaani-ctl start`.",
            "service": self.get_status(),
        }
