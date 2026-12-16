"""Named lighting scenes and how a scene becomes frames for one lamp.

A scene has a default setting for every lamp (``"all"``), optionally replaced per role. A setting
is a dict: ``{"on": False}`` to switch off, or any of ``"kelvin"`` (white), ``"rgb"``
(``"rrggbb"``) and ``"brightness"`` (percent). Roles map to lamp ids in the user's config.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import protocol

Setting = dict[str, Any]
Scene = dict[str, Any]

ROLES = ("key", "fill", "back", "far")

SCENES: dict[str, Scene] = {
    "daylight": {"about": "Baseline: neutral daylight white, full brightness",
                 "all": {"kelvin": 5600, "brightness": 100}},
    "tungsten": {"about": "Warm indoor bulb light: tests auto white balance on warm light",
                 "all": {"kelvin": 2700, "brightness": 80}},
    "cool": {"about": "Cool overcast/LED white",
             "all": {"kelvin": 6500, "brightness": 100}},
    "dim": {"about": "Low light: noise, night mode, focus hunting",
            "all": {"on": False}, "key": {"kelvin": 3200, "brightness": 8}},
    "near-dark": {"about": "Exposure floor: one far lamp at 1%",
                  "all": {"on": False}, "far": {"kelvin": 2700, "brightness": 1}},
    "mixed": {"about": "Mixed sources: warm key, cool fill and back",
              "all": {"kelvin": 6500, "brightness": 70}, "key": {"kelvin": 2700, "brightness": 100}},
    "backlit": {"about": "Strong light behind the subject: HDR and face exposure",
                "all": {"on": False}, "back": {"kelvin": 5600, "brightness": 100}},
    "side": {"about": "Hard side light, nothing else: contrast and shadow detail",
             "all": {"on": False}, "key": {"kelvin": 5000, "brightness": 100}},
    "red": {"about": "Saturated red cast: white-balance limits",
            "all": {"rgb": "ff0000", "brightness": 100}},
    "green": {"about": "Saturated green cast",
              "all": {"rgb": "00ff00", "brightness": 100}},
    "blue": {"about": "Saturated blue cast",
             "all": {"rgb": "0000ff", "brightness": 100}},
    "off": {"about": "All lamps off (room light only)",
            "all": {"on": False}},
}


def scene_roles(scene: Scene) -> set[str]:
    """The roles a scene treats specially."""
    return {k for k in scene if k not in ("about", "all")}


def lamp_setting(scene: Scene, lamp_id: str, roles: Mapping[str, str]) -> Setting:
    """The setting for one lamp: its role's entry if the scene has one, else the ``"all"`` entry."""
    for role, rid in roles.items():
        if rid.upper() == lamp_id.upper() and role in scene:
            return dict(scene[role])
    return dict(scene.get("all", {}))


def setting_frames(s: Setting) -> list[bytes]:
    """Frames that put a lamp into setting ``s``."""
    if s.get("on") is False:
        return [protocol.power(False)]
    out = [protocol.power(True)]
    if "kelvin" in s:
        out.append(protocol.white(s["kelvin"]))
    if "rgb" in s:
        out.append(protocol.color(*protocol.parse_rgb(s["rgb"])))
    if "brightness" in s:
        out.append(protocol.brightness(s["brightness"]))
    return out
