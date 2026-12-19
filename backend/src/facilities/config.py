"""Shared path/configuration helpers. Split mode never loads the legacy .env."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

def legacy_variables():
    values = {}
    if os.getenv("FACILITIES_SPLIT_MODE") != "1":
        try:
            for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
                name, sep, value = line.partition("=")
                if sep and name.strip() and not name.lstrip().startswith("#"):
                    values[name.strip()] = value.strip().strip('"').strip("'")
        except FileNotFoundError:
            pass
    return values

def runtime_variables():
    return {**legacy_variables(), **os.environ}

def configured_path(name, fallback):
    return Path(os.getenv(name) or fallback)
