"""User-owned config: which lamp id plays which role. Lives outside the package.

Lookup order: an explicit path, ``$GOVEE_H6076_CONFIG``, then
``$XDG_CONFIG_HOME/govee-h6076/config.json`` (default ``~/.config/govee-h6076/config.json``).
A missing file means no roles. Format::

    {"roles": {"key": "A1B2", "fill": "C3D4"}}
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

LAMP_ID = re.compile(r"^[0-9A-Fa-f]{4}$")


class ConfigError(ValueError):
    pass


def default_path() -> Path:
    env = os.environ.get("GOVEE_H6076_CONFIG")
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "govee-h6076" / "config.json"


def load_roles(path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Role name to upper-case lamp id. Raises :class:`ConfigError` on a malformed file."""
    p = Path(path).expanduser() if path else default_path()
    try:
        data = json.loads(p.read_text())
    except FileNotFoundError:
        if path or os.environ.get("GOVEE_H6076_CONFIG"):
            raise ConfigError(f"config not found: {p}") from None
        return {}
    except (OSError, ValueError) as e:
        raise ConfigError(f"{p}: {e}") from None
    return validate_roles(data.get("roles", {}) if isinstance(data, dict) else None, str(p))


def validate_roles(roles: object, where: str = "config") -> dict[str, str]:
    if not isinstance(roles, dict):
        raise ConfigError(f"{where}: \"roles\" must be an object of role -> lamp id")
    out: dict[str, str] = {}
    for role, lamp in roles.items():
        if not isinstance(role, str) or not role or LAMP_ID.match(role):
            raise ConfigError(f"{where}: role name {role!r} must be a word, not a lamp id")
        if not isinstance(lamp, str) or not LAMP_ID.match(lamp):
            raise ConfigError(f"{where}: role {role!r} needs a 4-hex-digit lamp id, got {lamp!r}")
        out[role] = lamp.upper()
    dupes = {v for v in out.values() if list(out.values()).count(v) > 1}
    if dupes:
        raise ConfigError(f"{where}: lamp {', '.join(sorted(dupes))} has more than one role")
    return out
