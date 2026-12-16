"""govee-h6076: control Govee H6076 lamps over Bluetooth LE.

Commands that change lamps need --lamp (repeatable) or --all, so nothing is switched by accident.
--lamp takes a lamp id (the advertised name's suffix, e.g. A1B2), a Bluetooth address, or a role
from your config file. Exit status: 0 when every targeted lamp acknowledged every command,
1 when any lamp failed (not found, could not connect, or did not acknowledge), 2 on usage errors.

examples:
  govee-h6076 scan
  govee-h6076 state --all
  govee-h6076 white 5600 --lamp key
  govee-h6076 color ff8000 --lamp A1B2 --lamp C3D4
  govee-h6076 scene tungsten --all
  govee-h6076 cycle --hold 5 --all
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence

from . import __version__
from . import protocol as P
from .config import ConfigError, default_path, load_roles
from .light import ClientFactory, DiscoveredLight, Light, discover
from .scenes import SCENES, lamp_setting, scene_roles, setting_frames

Scanner = Callable[[float], Awaitable[list[DiscoveredLight]]]
ACTIONS = ("on", "off", "color", "white", "brightness", "scene", "cycle", "identify")


class UsageError(Exception):
    pass


class SelectError(Exception):
    pass


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="govee-h6076", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="command", required=True, metavar="command")

    def cmd(name: str, help: str, targets: bool = True) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help, description=help)
        if targets:
            p.add_argument("--lamp", action="append", default=[], metavar="ID|ADDRESS|ROLE",
                           help="target this lamp (repeatable)")
            p.add_argument("--all", action="store_true", help="target every lamp found nearby")
            p.add_argument("--config", help=f"role config (default {default_path()})")
            p.add_argument("--scan-timeout", type=float, default=6.0, help="seconds (default 6)")
            p.add_argument("--ack-timeout", type=float, default=1.0,
                           help="seconds to wait for each acknowledgement (default 1)")
        return p

    cmd("scenes", "list the built-in scenes", targets=False)
    cmd("scan", "list lamps nearby, with their roles (lists all unless --lamp is given)")
    cmd("state", "report whether each lamp is on")
    cmd("identify", "flash each lamp red/blue in turn, then leave it warm white")
    cmd("on", "switch on")
    cmd("off", "switch off")
    cmd("color", "switch on at an RGB colour").add_argument("rgb", help="hex, e.g. ff8000")
    cmd("white", "switch on at a white colour temperature").add_argument(
        "kelvin", type=int, help=f"{P.KELVIN_RANGE[0]}-{P.KELVIN_RANGE[1]}")
    cmd("brightness", "set brightness").add_argument("percent", type=int, help="1-100")
    cmd("scene", "apply one scene").add_argument("name", help="see 'govee-h6076 scenes'")
    cmd("cycle", "step through every scene").add_argument(
        "--hold", type=float, default=5.0, help="seconds to hold each scene (default 5)")
    return ap


def select(lamps: Sequence[DiscoveredLight], wanted: Sequence[str],
           roles: dict[str, str]) -> list[DiscoveredLight]:
    """The lamps named by ``wanted`` (ids, addresses or roles); every name must match exactly one."""
    if not wanted:
        return list(lamps)
    chosen: list[DiscoveredLight] = []
    for w in wanted:
        key = roles.get(w, w).upper()
        hits = [l for l in lamps if key in (l.id.upper(), l.address.upper())]
        if not hits:
            seen = ", ".join(l.id for l in lamps) or "none"
            raise SelectError(f"{w}: not found nearby (found: {seen})")
        if len(hits) > 1:
            raise SelectError(f"{w}: matches {len(hits)} lamps; use the address instead: "
                              + ", ".join(l.address for l in hits))
        if hits[0] not in chosen:
            chosen.append(hits[0])
    return chosen


async def run(argv: Sequence[str] | None = None, *, scanner: Scanner = discover,
              client_factory: ClientFactory | None = None, out=None, err=None) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)

    if a.command == "scenes":
        for name, s in SCENES.items():
            print(f"  {name:10} {s['about']}", file=out)
        return 0

    try:
        roles = load_roles(a.config)
        frames = _frames(a)
        if a.command in ACTIONS and not (a.lamp or a.all):
            raise UsageError(f"{a.command} changes lamps: pass --lamp ID|ROLE (repeatable) or --all")
        if a.lamp and a.all:
            raise UsageError("pass --lamp or --all, not both")
    except (UsageError, ConfigError, ValueError) as e:
        print(f"govee-h6076: {e}", file=err)
        return 2

    unknown = [w for w in a.lamp if w not in roles and not looks_like_lamp(w)]
    if unknown:
        print(f"govee-h6076: unknown role or lamp id: {', '.join(unknown)} "
              f"(roles: {', '.join(roles) or 'none configured'})", file=err)
        return 2

    try:
        lamps = select(await scanner(a.scan_timeout), a.lamp, roles)
    except SelectError as e:
        print(f"govee-h6076: {e}", file=err)
        return 1
    except Exception as e:  # Bluetooth off, no permission, ...
        print(f"govee-h6076: scan failed: {e}", file=err)
        return 1
    if not lamps:
        print("govee-h6076: no Govee H6076 lamps found (Bluetooth on? lamps powered? "
              "Govee app closed?)", file=err)
        return 1

    role_of = {v: k for k, v in roles.items()}

    def label(l: DiscoveredLight) -> str:
        return f"  {l.id}  {role_of.get(l.id.upper(), ''):5}"

    if a.command == "scan":
        for l in lamps:
            print(f"{label(l)}  rssi {l.rssi:4}  {'encrypted' if l.encrypted else 'plain'}  "
                  f"{l.address}  {l.name}", file=out)
        return 0

    async def each(targets: Sequence[DiscoveredLight],
                   work: Callable[[Light], Awaitable[str]]) -> bool:
        """Run work on every lamp at once, print one line per lamp; True if all succeeded."""
        async def one(t: DiscoveredLight) -> tuple[bool, str]:
            try:
                async with Light(t, ack_timeout=a.ack_timeout,
                                 client_factory=client_factory) as light:
                    return True, await work(light)
            except Exception as e:  # report per lamp; the others carry on
                return False, f"error: {e}"

        results = await asyncio.gather(*(one(t) for t in targets))
        for t, (_, msg) in zip(targets, results):
            print(f"{label(t)}  {msg}", file=out)
        return all(ok for ok, _ in results)

    if a.command == "state":
        async def state(light: Light) -> str:
            return "on" if await light.get_power() else "off"
        return 0 if await each(lamps, state) else 1

    if a.command == "identify":
        ok = True
        for t in lamps:  # one at a time, so you can see which is which
            print(f"  flashing {t.id} {role_of.get(t.id.upper(), '')}", file=out)

            async def flash(light: Light) -> str:
                await light.send_all([P.power(True), P.brightness(100)])
                for _ in range(2):
                    await light.command(P.color(255, 0, 0))
                    await asyncio.sleep(0.7)
                    await light.command(P.color(0, 0, 255))
                    await asyncio.sleep(0.7)
                await light.command(P.white(3000))
                return "ok"
            ok = await each([t], flash) and ok
        return 0 if ok else 1

    if a.command in ("scene", "cycle"):
        names = list(SCENES) if a.command == "cycle" else [a.name]
        mapped = set(roles)
        ok = True
        for i, name in enumerate(names):
            scene = SCENES[name]
            print(f"scene {name}: {scene['about']}", file=out)
            missing = scene_roles(scene) - mapped
            if missing:
                print(f"govee-h6076: warning: role {', '.join(sorted(missing))} is not in your "
                      f"config; those lamps get the scene's default", file=err)
            async def apply(light: Light, scene=scene) -> str:
                await light.send_all(setting_frames(lamp_setting(scene, light.id, roles)))
                return "ok"
            ok = await each(lamps, apply) and ok
            if a.command == "cycle" and i < len(names) - 1:
                await asyncio.sleep(a.hold)
        return 0 if ok else 1

    async def send(light: Light) -> str:
        await light.send_all(frames)
        return "ok"
    return 0 if await each(lamps, send) else 1


def looks_like_lamp(text: str) -> bool:
    """Looks like a lamp id (4 hex digits) or a Bluetooth address / platform UUID."""
    t = text.replace(":", "").replace("-", "")
    return len(t) in (4, 12, 32) and all(c in "0123456789abcdefABCDEF" for c in t)


def _frames(a: argparse.Namespace) -> list[bytes]:
    """Frames for the simple set commands; validates their values (ValueError -> usage error)."""
    if a.command in ("on", "off"):
        return [P.power(a.command == "on")]
    if a.command == "color":
        return [P.power(True), P.color(*P.parse_rgb(a.rgb))]
    if a.command == "white":
        lo, hi = P.KELVIN_RANGE
        if not lo <= a.kelvin <= hi:
            raise ValueError(f"kelvin must be {lo}-{hi}")
        return [P.power(True), P.white(a.kelvin)]
    if a.command == "brightness":
        lo, hi = P.BRIGHTNESS_RANGE
        if not lo <= a.percent <= hi:
            raise ValueError(f"percent must be {lo}-{hi}")
        return [P.brightness(a.percent)]
    if a.command == "scene" and a.name not in SCENES:
        raise ValueError(f"no scene {a.name!r}; try: {', '.join(SCENES)}")
    if a.command == "cycle" and a.hold < 0:
        raise ValueError("--hold must be >= 0")
    return []


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return asyncio.run(run(argv))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
