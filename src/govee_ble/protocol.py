"""Govee H6076 Bluetooth LE protocol: 20-byte frames and the encrypted-channel cipher.

Pure functions, no Bluetooth. The protocol was reverse-engineered by the community; see the
"Protocol and attribution" section of the README for sources.
"""

from __future__ import annotations

import math
import os

FRAME_LEN = 20
SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
WRITE_CHAR = "00010203-0405-0607-0809-0a0b0c0d2b11"
NOTIFY_CHAR = "00010203-0405-0607-0809-0a0b0c0d2b10"
PRE_SHARED_KEY = b"MakingLifeSmarte"
#: Bit in the low byte of the advertised company id that marks the encrypted channel.
ENCRYPT_FLAG = 0x40
NAME_PREFIX = "Govee_H6076_"
#: Seven segments, little-endian, at frame bytes 12-13 of the colour payload.
ALL_SEGMENTS_MASK = (0x7F, 0x00)
KELVIN_RANGE = (2700, 6500)
KELVIN_STEP = 100
BRIGHTNESS_RANGE = (1, 100)


def frame(*payload: int) -> bytes:
    """A 20-byte frame: payload zero-padded, last byte the XOR of the first 19."""
    body = list(payload)[: FRAME_LEN - 1]
    body += [0] * (FRAME_LEN - 1 - len(body))
    x = 0
    for b in body:
        x ^= b
    return bytes(body + [x])


def keep_alive() -> bytes:
    """Also the power query: the lamp replies ``aa 01 <on>``."""
    return frame(0xAA, 0x01)


def power(on: bool) -> bytes:
    return frame(0x33, 0x01, 1 if on else 0)


def brightness(percent: int) -> bytes:
    """Brightness 1-100 %, clamped. 0 % is not "off" on these lamps; off is :func:`power`."""
    lo, hi = BRIGHTNESS_RANGE
    return frame(0x33, 0x04, max(lo, min(hi, int(percent))))


def color(r: int, g: int, b: int) -> bytes:
    """All seven segments to one RGB colour (the lamp has no whole-device colour opcode)."""
    return frame(0x33, 0x05, 0x15, 0x01, r, g, b, 0, 0, 0, 0, 0, *ALL_SEGMENTS_MASK)


def white(kelvin: int) -> bytes:
    """White at a colour temperature, clamped to 2700-6500 K in 100 K steps.

    The lamp renders its own white; the RGB in bytes 4-6 is ignored and bytes 9-11 carry the
    matching preview colour that the vendor app stores.
    """
    k = clamp_kelvin(kelvin)
    pr, pg, pb = kelvin_preview(k)
    return frame(0x33, 0x05, 0x15, 0x01, 0xFF, 0xFF, 0xFF, k >> 8, k & 0xFF, pr, pg, pb,
                 *ALL_SEGMENTS_MASK)


def clamp_kelvin(kelvin: int) -> int:
    lo, hi = KELVIN_RANGE
    k = (int(kelvin) + KELVIN_STEP // 2) // KELVIN_STEP * KELVIN_STEP
    return max(lo, min(hi, k))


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
    return frame(0xE7, step, *os.urandom(17))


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
        self._aes = Cipher(algorithms.AES(bytes(key)), modes.ECB())
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self._schedule = s

    def _rc4(self, data: bytes) -> bytes:
        s = list(self._schedule)
        i = j = 0
        out = bytearray()
        for byte in data:
            i = (i + 1) & 0xFF
            j = (j + s[i]) & 0xFF
            s[i], s[j] = s[j], s[i]
            out.append(byte ^ s[(s[i] + s[j]) & 0xFF])
        return bytes(out)

    def _run(self, data: bytes, encrypt: bool) -> bytes:
        n = len(data) // 16 * 16
        op = self._aes.encryptor() if encrypt else self._aes.decryptor()
        head = op.update(bytes(data[:n])) + op.finalize() if n else b""
        return head + self._rc4(bytes(data[n:]))

    def encrypt(self, plain: bytes) -> bytes:
        return self._run(plain, True)

    def decrypt(self, wire: bytes) -> bytes:
        return self._run(wire, False)
