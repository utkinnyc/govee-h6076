"""Govee H6076 Bluetooth LE protocol: 20-byte frames and the encrypted-channel cipher.

Pure functions, no Bluetooth. The protocol was reverse-engineered by the community; see
docs/PROTOCOL.md for the frames and the sources.
"""

from __future__ import annotations

import math
import os

from . import _native

FRAME_LEN = _native.FRAME_LEN
SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
WRITE_CHAR = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_CHAR = "00010203-0405-0607-0809-0a0b0c0d2b10"
PRE_SHARED_KEY = _native.PRE_SHARED_KEY
#: Bit in the low byte of the advertised company id that marks the encrypted channel.
ENCRYPT_FLAG = 0x40
NAME_PREFIX = "Govee_H6076_"
#: Seven segments, little-endian, at frame bytes 12-13 of the colour payload.
ALL_SEGMENTS_MASK = _native.ALL_SEGMENTS_MASK
KELVIN_RANGE = _native.KELVIN_RANGE
KELVIN_STEP = _native.KELVIN_STEP
BRIGHTNESS_RANGE = _native.BRIGHTNESS_RANGE


def frame(*payload: int) -> bytes:
    """A 20-byte frame: payload zero-padded, last byte the XOR of the first 19."""
    return _native.frame(bytes(payload[:FRAME_LEN - 1]))


def keep_alive() -> bytes:
    """Also the power query: the lamp replies ``aa 01 <on>``."""
    return _native.keep_alive()


def power(on: bool) -> bytes:
    return _native.power(bool(on))


def _i64(value: int) -> int:
    # Python accepts arbitrarily large values and the packet API clamps them.
    return min(2**63 - 1, max(-(2**63), int(value)))


def brightness(percent: int) -> bytes:
    """Brightness 1-100 %, clamped. 0 % is not "off" on these lamps; off is :func:`power`."""
    return _native.brightness(_i64(percent))


def color(r: int, g: int, b: int) -> bytes:
    """All seven segments to one RGB colour (the lamp has no whole-device colour opcode)."""
    return _native.color(bytes((r, g, b)))


def white(kelvin: int) -> bytes:
    """White at a colour temperature, clamped to 2700-6500 K in 100 K steps.

    The lamp renders its own white; the RGB in bytes 4-6 is ignored and bytes 9-11 carry the
    matching preview colour that the vendor app stores.
    """
    return _native.white(_i64(kelvin))


def clamp_kelvin(kelvin: int) -> int:
    return _native.clamp_kelvin(_i64(kelvin))


def kelvin_preview(kelvin: int) -> tuple[int, int, int]:
    """Approximate sRGB of a black body at ``kelvin`` (Tanner Helland's fit)."""
    t = kelvin / 100
    r = 255 if t <= 66 else 329.698727446 * ((t - 60) ** -0.1332047592)
    g = (99.4708025861 * math.log(t) - 161.1195681661 if t <= 66
         else 288.1221695283 * ((t - 60) ** -0.0755148492))
    b = 255 if t >= 66 else (0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    r8, g8, b8 = (int(max(0, min(255, v))) for v in (r, g, b))
    return r8, g8, b8


def handshake(step: int) -> bytes:
    """``e7 01`` asks for a session key, ``e7 02`` confirms it; 17 random fill bytes."""
    return _native.handshake(bytes((step,))[0], os.urandom(17))


def parse_rgb(text: str) -> tuple[int, int, int]:
    """``"ff8000"`` or ``"#ff8000"`` to ``(255, 128, 0)``; ``ValueError`` otherwise."""
    h = text.strip().lstrip("#")
    if len(h) != 6:
        raise ValueError(f"expected 6 hex digits like ff8000, got {text!r}")
    r, g, b = bytes.fromhex(h)
    return r, g, b


class FrameCipher:
    """AES-128 ECB over whole 16-byte blocks, RC4 (same key) over the remainder."""

    def __init__(self, key: bytes) -> None:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        if len(key) != 16:
            raise ValueError("key must be 16 bytes")
        self._key = bytes(key)
        self._aes = Cipher(algorithms.AES(self._key), modes.ECB())

    def _run(self, data: bytes, encrypt: bool) -> bytes:
        n = len(data) // 16 * 16
        op = self._aes.encryptor() if encrypt else self._aes.decryptor()
        head = op.update(bytes(data[:n])) + op.finalize() if n else b""
        return head + _native.transform_tail(self._key, bytes(data[n:]))

    def encrypt(self, plain: bytes) -> bytes:
        return self._run(plain, True)

    def decrypt(self, wire: bytes) -> bytes:
        return self._run(wire, False)
