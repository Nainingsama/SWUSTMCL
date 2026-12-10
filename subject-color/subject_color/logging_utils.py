"""日志初始化。日志只走 stderr / 文件，保证 CLI stdout 是干净 JSON。"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

_CONFIGURED = False


def setup_logging(
    level: str = "INFO",
    log_file: str | Path | None = None,
    fmt: str | None = None,
) -> None:
    global _CONFIGURED
    root = logging.getLogger("subject_color")
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    root.propagate = False
    if _CONFIGURED:
        return

    formatter = logging.Formatter(fmt or "%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    if log_file:
        path = Path(log_file).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

    _CONFIGURED = True
