"""Service entrypoint for systemd (`python -m vaani.server`).

Runs Uvicorn with HTTP GET/POST access logging disabled by default while writing
application/worker logs to both stdout (journald) and ``data/vaani.log``.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import uvicorn

from vaani import DEFAULT_DATA_DIR, DEFAULT_HOST, DEFAULT_PORT, REPO_ROOT


def _configure_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    log_path = data_dir / "vaani.log"
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not any(isinstance(h, logging.FileHandler) for h in root_logger.handlers):
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(fmt)
        root_logger.addHandler(fh)
    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in root_logger.handlers):
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root_logger.addHandler(sh)


def main() -> int:
    host = os.environ.get("VAANI_HOST", DEFAULT_HOST)
    port = int(os.environ.get("VAANI_PORT", str(DEFAULT_PORT)))
    data_dir = Path(os.environ.get("VAANI_DATA_DIR") or DEFAULT_DATA_DIR).resolve()
    access_log = os.environ.get("VAANI_ACCESS_LOG", "").lower() in {"1", "true", "yes"}

    _configure_logging(data_dir)
    logging.getLogger("vaani.server").info(
        "Starting vaani service on http://%s:%d (data_dir=%s)",
        host,
        port,
        data_dir,
    )

    uvicorn.run(
        "vaani.app:app",
        host=host,
        port=port,
        access_log=access_log,
        app_dir=str(REPO_ROOT),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
