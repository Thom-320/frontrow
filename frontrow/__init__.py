"""Frontrow: live ears, vision, search, and enhanced notes for AI agents via MCP."""

import os

__version__ = "0.2.0"


def env(primary: str, legacy: str | None = None, default: str = "") -> str:
    """Read primary env var (`FRONTROW_*`), falling back to legacy name if set."""
    val = os.environ.get(primary)
    if val is not None and val.strip() != "":
        return val.strip()
    if legacy:
        old = os.environ.get(legacy)
        if old is not None and old.strip() != "":
            return old.strip()
    return default
