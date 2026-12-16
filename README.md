# govee-ble

Control Govee H6076 lamps over Bluetooth LE from Python or the command line. No Govee account, cloud
or Wi-Fi "LAN Control" setup is needed.

- `govee-ble` CLI: scan, state, on/off, brightness, white (colour temperature), RGB colour, named
  lighting scenes, a scene cycle, and an identify flash.
- `govee_ble` library: a typed, async `Light` API used as an async context manager.

## Supported hardware

| Model | Status |
|---|---|
| Govee H6076 (Lyra floor lamp), advertising as `Govee_H6076_xxxx` | Supported, encrypted and plain channel |
| Other Govee models | Not supported; discovery only lists H6076 lamps |

Each lamp accepts one Bluetooth connection at a time, so close the Govee Home app (or anything else
connected to the lamp) first. Lamps keep their state after `govee-ble` disconnects.

## Install (private)

Requires Python 3.10 or newer and a Bluetooth LE adapter supported by
[bleak](https://github.com/hbldh/bleak) (macOS, Linux with BlueZ, Windows).

```sh
# from a clone of this private repository
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .

# or straight from the private Git repository you have access to
python -m pip install "git+ssh://git@github.com/utkinnyc/govee-ble.git"
```

On macOS, the terminal app running `govee-ble` needs Bluetooth permission (System Settings ›
Privacy & Security › Bluetooth) the first time it scans.

## Command line

```sh
govee-ble scan                          # lamps nearby: id, role, signal, channel, address
govee-ble scenes                        # list the built-in scenes
govee-ble state --all                   # on/off for every lamp found
govee-ble on --lamp A1B2                # one lamp by id (the advertised name's suffix)
govee-ble off --lamp key --lamp fill    # lamps by role from your config
govee-ble brightness 30 --all           # 1-100 %
govee-ble white 5600 --lamp key         # 2700-6500 K
govee-ble color ff8000 --lamp A1B2      # RGB hex
govee-ble scene tungsten --all
govee-ble cycle --hold 5 --all          # step through every scene
govee-ble identify --all                # flash each lamp in turn, to tell them apart
govee-ble <command> --help              # every option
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
Run `govee-ble scenes` for descriptions. A scene that names a role you have not mapped prints a
warning, and that lamp gets the scene's default.

## Lamp roles (your config)

Roles live in a file you own, outside this package. `govee-ble` looks for, in order:

1. `--config PATH`
2. `$GOVEE_BLE_CONFIG`
3. `$XDG_CONFIG_HOME/govee-ble/config.json`, default `~/.config/govee-ble/config.json`

```json
{"roles": {"key": "A1B2", "fill": "C3D4", "back": "E5F6", "far": "0A0B"}}
```

The ids above are made up. Run `govee-ble scan` and `govee-ble identify --all` to find yours. Each
id is 4 hex digits; each lamp may have at most one role. Without a config, everything works by id.

## Library

```python
import asyncio
from govee_ble import Light, discover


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
from govee_ble import SCENES, lamp_setting, load_roles

roles = load_roles()                              # {} when you have no config
await light.apply(lamp_setting(SCENES["mixed"], light.id, roles))
```

Catch `GoveeError` for connection and acknowledgement failures. Invalid input raises `ValueError`.

- `ConnectionFailed`: could not connect or finish the encrypted handshake. The connection is closed.
- `NoAcknowledgement`: the lamp did not acknowledge a command within `ack_timeout`.
- `ValueError`: a value outside the lamp's range, raised before anything is sent.

Leaving the `async with` block always disconnects, including after an exception. For raw frames,
`govee_ble.protocol` builds them and `Light.send()` returns the acknowledgement or `None`.

## Protocol and attribution

The H6076 protocol was reverse-engineered by the community; this package re-implements it from
these sources:

- Kalisen/argb-controller, `docs/phase2-govee-ble.md`: H6076 handshake and frames, test vectors.
- teh-hippo/ha-govee-led-ble: H6076 profile (Kelvin range, white frame layout).
- Brady Woods, govee-ble-local (PyPI): the encrypted channel.
- Tanner Helland's black-body colour fit, for the white preview colour.

| Item | Value |
|---|---|
| Advertisement | `Govee_H6076_xxxx`; bit `0x40` in the company id's low byte = encrypted channel |
| GATT | service `…1910`, write `…2b11` (without response), replies notify on `…2b10` |
| Frame | 20 bytes, last byte XOR of the first 19 |
| Cipher | AES-128 ECB on bytes 0-15, RC4 (same key) on bytes 16-19 |
| Handshake | `e7 01 <random>` under key `MakingLifeSmarte`; the reply carries the 16-byte session key; `e7 02` confirms; then everything uses the session key |
| Power / query | `33 01 01\|00` / `aa 01` → `aa 01 <on>` |
| Brightness | `33 04 <1-100>` |
| Colour, all 7 segments | `33 05 15 01 R G B 00 00 00 00 00 7f 00` |
| White | `33 05 15 01 ff ff ff <K hi> <K lo> <preview RGB> 7f 00`, 2700-6500 K |

On the encrypted channel, plain frames are ignored and the lamp drops the link after about 10 s.
Lamps retransmit replies; `govee-ble` ignores repeats within one request and discards leftovers
before the next one. A delayed duplicate can still match a subsequent command with the same prefix.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests    # offline: frames, cipher, scenes, config,
                                                  # and a fake lamp for Light and the CLI
```

The tests never touch Bluetooth.

## Limitations

- H6076 only. Segment-level colour, effects, music modes and timers are not implemented.
- The state query reports power only; the lamp does not report brightness or colour here.
- Discovery depends on advertisements: a lamp connected to another app may not appear.
- Acknowledgements confirm receipt, not the visible result.
