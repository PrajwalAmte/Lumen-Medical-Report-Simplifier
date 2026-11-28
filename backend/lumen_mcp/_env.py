"""
Environment for running Lumen's pipeline as a local tool.

Import this module before anything from ``app.*``: settings are read when
``app.core.config`` is first imported.  Explicit environment variables still
win (``setdefault``), except the vision switch, which is a privacy control.
"""

from __future__ import annotations

import os

os.environ.setdefault("STORAGE_TYPE", "local")    # no S3 needed for local files
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("LOG_LEVEL", "WARNING")

# The cloud vision tier would send report images to an external API.
ALLOW_VISION = os.environ.get("LUMEN_MCP_ALLOW_VISION", "").lower() == "true"
os.environ["VISION_ENABLED"] = "true" if ALLOW_VISION else "false"

from app.core.config import settings  # noqa: E402

# Also enforce it on the live settings object, in case app.* was imported first.
settings.VISION_ENABLED = ALLOW_VISION
