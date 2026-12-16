"""Async Bluetooth LE control of one Govee H6076 lamp.

    async with Light(found) as light:
        await light.set_power(True)
        await light.set_white(5600)
        await light.set_brightness(40)

Every setter waits for the lamp's acknowledgement and raises :class:`NoAcknowledgement` without
one. The connection is always closed on leaving the ``async with`` block, even after an error.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from . import protocol as P
from .scenes import Setting, setting_frames


class GoveeError(Exception):
    """Base class for lamp errors."""


class ConnectionFailed(GoveeError):
    """Could not connect to the lamp or complete the encrypted handshake."""


class NoAcknowledgement(GoveeError):
    """The lamp did not acknowledge a command in time."""


class BleClient(Protocol):
    """The subset of ``bleak.BleakClient`` that :class:`Light` uses (fakes implement this)."""

    @property
    def is_connected(self) -> bool: ...
    async def connect(self) -> Any: ...
    async def disconnect(self) -> Any: ...
    async def start_notify(self, char: str, callback: Callable[[Any, bytearray], None], /) -> None: ...
    async def write_gatt_char(self, char: str, data: bytes, /, response: bool = ...) -> None: ...


ClientFactory = Callable[[Any, float], BleClient]


@dataclass(frozen=True)
class DiscoveredLight:
    """A lamp seen in a Bluetooth scan. ``id`` is the advertised name's 4-hex-digit suffix."""

    id: str
    name: str
    address: str
    rssi: int
    encrypted: bool
    device: Any = None  # the backend's device handle (``bleak.BLEDevice``), or the address

    @classmethod
    def from_advertisement(cls, device: Any, adv: Any) -> DiscoveredLight | None:
        name = getattr(device, "name", None) or getattr(adv, "local_name", None) or ""
        if not name.startswith(P.NAME_PREFIX):
            return None
        company = next(iter(getattr(adv, "manufacturer_data", None) or {}), 0)
        return cls(id=name[len(P.NAME_PREFIX):].upper(), name=name, address=device.address,
                   rssi=getattr(adv, "rssi", 0), encrypted=bool(company & P.ENCRYPT_FLAG),
                   device=device)


async def discover(timeout: float = 6.0) -> list[DiscoveredLight]:
    """Scan for H6076 lamps, sorted by id."""
    from bleak import BleakScanner

    found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    lamps = [DiscoveredLight.from_advertisement(d, adv) for d, adv in found.values()]
    return sorted((l for l in lamps if l), key=lambda l: (l.id, l.address))


def _bleak_client(device: Any, timeout: float) -> BleClient:
    from bleak import BleakClient

    return BleakClient(device, timeout=timeout)


class Light:
    """One connection to one lamp: connect, handshake, write frames, wait for replies."""

    def __init__(self, target: DiscoveredLight, *, ack_timeout: float = 1.0,
                 connect_timeout: float = 20.0,
                 client_factory: ClientFactory | None = None) -> None:
        self.target = target
        self.ack_timeout = ack_timeout
        self.connect_timeout = connect_timeout
        self._factory = client_factory or _bleak_client
        self._client: BleClient | None = None
        self._cipher: P.FrameCipher | None = None
        self._send_lock = asyncio.Lock()
        self._replies: asyncio.Queue[bytes] = asyncio.Queue()

    @property
    def id(self) -> str:
        return self.target.id

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    async def __aenter__(self) -> Light:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # ------------------------------------------------------------ session

    async def connect(self) -> None:
        """Connect and, on the encrypted channel, agree a session key. Raises ConnectionFailed."""
        await self.close()
        self._replies, self._cipher = asyncio.Queue(), None
        self._client = self._factory(self.target.device or self.target.address, self.connect_timeout)
        try:
            await self._client.connect()
            await self._client.start_notify(P.NOTIFY_CHAR, self._on_notify)
            if self.target.encrypted:
                psk = P.FrameCipher(P.PRE_SHARED_KEY)
                reply = await self._exchange(P.handshake(1), psk, 6.0)
                if reply is None:
                    raise ConnectionFailed(
                        f"{self.id}: no session key (is another app connected to this lamp?)")
                key = reply[2:18]
                # The lamp confirms e7 02, but keys work without seeing it; don't fail on it.
                await self._exchange(P.handshake(2), psk, 1.0)
                self._cipher = P.FrameCipher(key)
        except BaseException as e:
            await self.close()
            if isinstance(e, GoveeError) or not isinstance(e, Exception):
                raise
            raise ConnectionFailed(f"{self.id}: {e or type(e).__name__}") from e

    async def close(self) -> None:
        client, self._client, self._cipher = self._client, None, None
        if client is not None:
            try:
                if client.is_connected:
                    await client.disconnect()
            except Exception:
                pass  # already gone; nothing else to release

    # ------------------------------------------------------------ wire

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        self._replies.put_nowait(bytes(data))

    async def _replies_until(self, cipher: P.FrameCipher | None,
                             timeout: float) -> AsyncIterator[bytes]:
        deadline = time.monotonic() + timeout
        seen: set[bytes] = set()
        while (left := deadline - time.monotonic()) > 0:
            try:
                wire = await asyncio.wait_for(self._replies.get(), left)
            except asyncio.TimeoutError:
                return
            if wire in seen:  # the lamp retransmits replies; one per request is enough
                continue
            seen.add(wire)
            if len(wire) != P.FRAME_LEN:
                continue
            plain = cipher.decrypt(wire) if cipher else wire
            if P.frame(*plain[:-1]) == plain:
                yield plain

    async def _exchange(self, plain: bytes, cipher: P.FrameCipher | None,
                        timeout: float) -> bytes | None:
        """Write one frame, return the reply with the same first two bytes, or None on timeout.

        Replies left over from earlier requests (late retransmits) are dropped first, so a
        repeated identical command waits for its own acknowledgement.
        """
        if self._client is None:
            raise GoveeError(f"{self.id}: not connected")
        while not self._replies.empty():
            self._replies.get_nowait()
        wire = cipher.encrypt(plain) if cipher else plain
        await self._client.write_gatt_char(P.WRITE_CHAR, wire, response=False)
        async for reply in self._replies_until(cipher, timeout):
            if reply[:2] == plain[:2]:
                return reply
        return None

    async def send(self, plain: bytes, *, timeout: float | None = None) -> bytes | None:
        """Low level: write one frame; return its acknowledgement, or None without one."""
        # One reply queue per lamp. Concurrent requests must not consume each other's replies.
        async with self._send_lock:
            wait = self.ack_timeout if timeout is None else timeout
            return await self._exchange(plain, self._cipher, wait)

    async def command(self, plain: bytes) -> bytes:
        """Write one frame and require its acknowledgement."""
        reply = await self.send(plain)
        if reply is None:
            raise NoAcknowledgement(f"{self.id}: no acknowledgement for {plain[:2].hex()}")
        return reply

    # ------------------------------------------------------------ high level

    async def get_power(self) -> bool:
        return bool((await self.command(P.keep_alive()))[2])

    async def set_power(self, on: bool) -> None:
        await self.command(P.power(on))

    async def set_brightness(self, percent: int) -> None:
        lo, hi = P.BRIGHTNESS_RANGE
        if not lo <= percent <= hi:
            raise ValueError(f"brightness must be {lo}-{hi} %, got {percent}")
        await self.command(P.brightness(percent))

    async def set_white(self, kelvin: int) -> None:
        lo, hi = P.KELVIN_RANGE
        if not lo <= kelvin <= hi:
            raise ValueError(f"colour temperature must be {lo}-{hi} K, got {kelvin}")
        await self.command(P.white(kelvin))

    async def set_color(self, r: int, g: int, b: int) -> None:
        if not all(0 <= c <= 255 for c in (r, g, b)):
            raise ValueError("RGB components must be 0-255")
        await self.command(P.color(r, g, b))

    async def apply(self, setting: Setting) -> None:
        """Apply a scene setting (see :mod:`govee_h6076.scenes`)."""
        await self.send_all(setting_frames(setting))

    async def send_all(self, frames: Iterable[bytes]) -> None:
        """Send frames in order; raise NoAcknowledgement naming how many were acknowledged."""
        frames = list(frames)
        acked = [await self.send(f) is not None for f in frames]
        if not all(acked):
            raise NoAcknowledgement(f"{self.id}: {sum(acked)}/{len(acked)} commands acknowledged")
