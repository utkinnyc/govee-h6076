# govee-h6076

An async Python library and command-line tool for **Govee H6076** lamps over Bluetooth LE. No Govee
account, cloud or Wi-Fi "LAN Control" setup is needed.

It is not affiliated with or endorsed by Govee. The Bluetooth protocol is documented in
[docs/PROTOCOL.md](docs/PROTOCOL.md).

- Python 3.10 or newer; dependencies: [bleak](https://github.com/hbldh/bleak) and
  [cryptography](https://cryptography.io)
- Importing the package never scans, connects or changes a lamp
- Tested offline against a simulated lamp

- `govee-h6076` CLI: scan, state, on/off, brightness, white (colour temperature), RGB colour, named
  lighting scenes, a scene cycle, and an identify flash.
- `govee_h6076` library: a typed, async `Light` API used as an async context manager.

## Supported hardware

| Model | Status |
|---|---|
| Govee H6076 (Lyra floor lamp), advertising as `Govee_H6076_xxxx` | Supported, encrypted and plain channel |
| Other Govee models | Not supported; discovery only lists H6076 lamps |

Each lamp accepts one Bluetooth connection at a time, so close the Govee Home app (or anything else
connected to the lamp) first. Lamps keep their state after `govee-h6076` disconnects.

## Install

Requires Python 3.10 or newer and a Bluetooth LE adapter supported by
[bleak](https://github.com/hbldh/bleak) (macOS, Linux with BlueZ, Windows).

```sh
# After the first PyPI release
python -m pip install govee-h6076
```

Release wheels include the compiled Rust extension. Installing from a source archive or
checkout requires Cargo and Rust 1.85 or newer. Until the first PyPI release, use the
checkout instructions under Development.

On macOS, the terminal app running `govee-h6076` needs Bluetooth permission (System Settings ›
Privacy & Security › Bluetooth) the first time it scans.

## Command line

```sh
govee-h6076 scan                          # lamps nearby: id, role, signal, channel, address
govee-h6076 scenes                        # list the built-in scenes
govee-h6076 state --all                   # on/off for every lamp found
govee-h6076 on --lamp A1B2                # one lamp by id (the advertised name's suffix)
govee-h6076 off --lamp key --lamp fill    # lamps by role from your config
govee-h6076 brightness 30 --all           # 1-100 %
govee-h6076 white 5600 --lamp key         # 2700-6500 K
govee-h6076 color ff8000 --lamp A1B2      # RGB hex
govee-h6076 scene tungsten --all
govee-h6076 cycle --hold 5 --all          # step through every scene
govee-h6076 identify --all                # flash each lamp in turn, to tell them apart
govee-h6076 <command> --help              # every option
govee-h6076 --version
```

Safety rules built into the CLI:

- Every command that changes a lamp needs `--lamp` (repeatable) or `--all`. Nothing is switched by
  default.
- A `--lamp` name must match exactly one lamp nearby, or the command stops before touching any lamp.
  An unknown role is a usage error. If two lamps share an id suffix, use the Bluetooth address.
- `--lamp` accepts a 4-hex-digit id, a Bluetooth address (or the platform UUID macOS uses), or a
  role from your config.

Exit status:

| Code | Meaning |
|---|---|
| 0 | Every targeted lamp acknowledged every command |
| 1 | A lamp was not found, could not connect, or did not acknowledge a command |
| 2 | Usage error: bad arguments, values out of range, unknown scene or role, bad config |
| 130 | Interrupted |

Every lamp is reported on its own line, so one failing lamp does not hide the others' results.

### Built-in scenes

`daylight`, `tungsten`, `cool`, `dim`, `near-dark`, `mixed`, `backlit`, `side`, `red`, `green`,
`blue`, `off`. Each sets a default for every lamp and may set something else for the roles `key`,
`fill`, `back` or `far` (for example `backlit` switches everything off except the `back` lamp).
Run `govee-h6076 scenes` for descriptions. A scene that names a role you have not mapped prints a
warning, and that lamp gets the scene's default.

## Lamp roles (your config)

Roles live in a file you own, outside this package. `govee-h6076` looks for, in order:

1. `--config PATH`
2. `$GOVEE_H6076_CONFIG`
3. `$XDG_CONFIG_HOME/govee-h6076/config.json`, default `~/.config/govee-h6076/config.json`

```json
{"roles": {"key": "A1B2", "fill": "C3D4", "back": "E5F6", "far": "0A0B"}}
```

The ids above are made up. Run `govee-h6076 scan` and `govee-h6076 identify --all` to find yours. Each
id is 4 hex digits; each lamp may have at most one role. Without a config, everything works by id.

## Library

```python
import asyncio
from govee_h6076 import Light, discover


async def main() -> None:
    lamps = await discover(timeout=6.0)          # list[DiscoveredLight], sorted by id
    for found in lamps:
        print(found.id, found.address, found.rssi, found.encrypted)

    matches = [lamp for lamp in lamps if lamp.id == "A1B2"]  # replace with your lamp ID
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one matching lamp")
    target = matches[0]
    async with Light(target, ack_timeout=1.0) as light:
        await light.set_power(True)
        await light.set_white(4000)              # 2700-6500 K
        await light.set_brightness(60)           # 1-100 %
        await light.set_color(255, 128, 0)
        print("on" if await light.get_power() else "off")


asyncio.run(main())
```

To apply a scene, add these lines inside the same `async with` block.

```python
from govee_h6076 import SCENES, lamp_setting, load_roles

roles = load_roles()                              # {} when you have no config
await light.apply(lamp_setting(SCENES["mixed"], light.id, roles))
```

Catch `GoveeError` for connection and acknowledgement failures. Invalid input raises `ValueError`.

- `ConnectionFailed`: could not connect or finish the encrypted handshake. The connection is closed.
- `NoAcknowledgement`: the lamp did not acknowledge a command within `ack_timeout`.
- `ValueError`: a value outside the lamp's range, raised before anything is sent.

Leaving the `async with` block always disconnects, including after an exception. For raw frames,
`govee_h6076.protocol` builds them and `Light.send()` returns the acknowledgement or `None`.

## Protocol and attribution

The H6076 protocol was reverse-engineered by the community; this package re-implements it from
Kalisen/argb-controller, teh-hippo/ha-govee-led-ble and Brady Woods's govee-ble-local (all MIT
licensed). Frames, the encrypted channel, the handshake and the sources are in
[docs/PROTOCOL.md](docs/PROTOCOL.md).

## Development

The allocation-free [Rust core](rust/core) builds and validates packets, checks device
limits and calculates colour previews. Its [session](rust/core/src/session.rs) runs the
handshake, selects the key, applies the frame cipher and matches acknowledgements.
The Python SDK uses the core through PyO3. Embedded clients can use it directly with
`no_std`.

Each platform supplies Bluetooth I/O, timers, random bytes and AES-128 block operations.
The Python package also provides the async API, named scenes, configuration and CLI.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -B -m unittest discover -s tests
cargo test --manifest-path rust/core/Cargo.toml
```

Reinstall after changing Rust code. The tests use a simulated lamp and never touch
Bluetooth. For a native embedded build, install the Rust target and build the core directly.

```sh
rustup target add riscv32imafc-unknown-none-elf
cargo build --release --manifest-path rust/core/Cargo.toml --target riscv32imafc-unknown-none-elf
```

The release workflow checks the wheels and source distribution before publishing a
matching version tag to PyPI and GitHub. Pull requests and ordinary pushes run checks only.

## Limitations

- H6076 only. Segment-level colour, effects, music modes and timers are not implemented.
- The state query reports power only; the lamp does not report brightness or colour here.
- Discovery depends on advertisements: a lamp connected to another app may not appear.
- Acknowledgements confirm receipt, not the visible result.

## License

MIT. See [LICENSE](LICENSE).
