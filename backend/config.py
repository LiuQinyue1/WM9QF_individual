"""Read non-secret business settings from a single TOML file."""

import tomllib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
with (BASE_DIR / "config.toml").open("rb") as stream:
    CONFIG = tomllib.load(stream)


def limit(name: str) -> int:
    """Return a configured positive integer limit."""
    value = CONFIG["limits"][name]
    if not isinstance(value, int) or value < 1:
        raise ValueError(f"Invalid positive limit: {name}")
    return value


def local_mode(request: object) -> dict[str, bool]:
    """Identify the disposable demo in the UI without exposing settings or secrets."""
    from django.conf import settings

    return {"temporary_demo": getattr(settings, "BASKET_DEMO", False)}
