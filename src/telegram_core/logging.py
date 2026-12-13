"""Conservative logging setup: metadata only, no Telegram payloads."""

from __future__ import annotations

import logging
import os


def configure_logging() -> None:
    level_name = os.environ.get("TELEGRAM_CORE_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s level=%(levelname)s logger=%(name)s event=%(message)s",
    )
    # The wrapper may process raw updates internally. Keep its logs above INFO
    # regardless of the application's level so message bodies cannot leak.
    logging.getLogger("telegram").setLevel(logging.WARNING)
