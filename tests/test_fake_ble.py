"""Light and CLI against a fake lamp that speaks the encrypted protocol. No Bluetooth needed."""

import asyncio
import contextlib
import io
import os
import tempfile
import json
import unittest

from govee_h6076 import protocol as P
from govee_h6076.cli import run
from govee_h6076.light import ConnectionFailed, DiscoveredLight, Light, NoAcknowledgement

SESSION_KEY = bytes(range(0x10, 0x20))


class FakeLamp:
    """A BleakClient stand-in: decrypts writes, updates state, notifies (twice) with replies."""

    def __init__(self, *, encrypted=True, fail_connect=False, no_session=False, ignore=(),
                 repeats=2):
        self.encrypted = encrypted
        self.fail_connect = fail_connect
        self.no_session = no_session
        self.ignore = set(ignore)  # first-two-byte prefixes it never acknowledges
        self.repeats = repeats
        self.is_connected = False
        self.disconnects = 0
        self.on = False
        self.brightness = None
        self.written = []  # plain frames received
        self._cipher = None
        self._callback = None

    def factory(self, device, timeout):
        return self

    async def connect(self):
        if self.fail_connect:
            raise OSError("device unreachable")
        self.is_connected = True
        self._cipher = P.FrameCipher(P.PRE_SHARED_KEY) if self.encrypted else None

    async def disconnect(self):
        self.is_connected = False
        self.disconnects += 1

    async def start_notify(self, char, callback):
        assert char == P.NOTIFY_CHAR
        self._callback = callback

    def _notify(self, plain, cipher):
        wire = cipher.encrypt(plain) if cipher else plain
        loop = asyncio.get_running_loop()
        for i in range(self.repeats):  # real lamps retransmit replies
            loop.call_later(0.001 * (i + 1), self._callback, P.NOTIFY_CHAR, bytearray(wire))

    async def write_gatt_char(self, char, data, response=False):
        assert char == P.WRITE_CHAR and self.is_connected
        cipher = self._cipher
        plain = cipher.decrypt(data) if cipher else bytes(data)
        self.written.append(plain)
        head = plain[:2]
        if head == b"\xe7\x02":
            self._cipher = P.FrameCipher(SESSION_KEY)
        if head in self.ignore:
            return
        if head == b"\xe7\x01":
            if not self.no_session:
                self._notify(P.frame(0xE7, 0x01, *SESSION_KEY), cipher)
        elif head == b"\xe7\x02":
            self._notify(P.frame(0xE7, 0x02), cipher)
        elif head == b"\xaa\x01":
            self._notify(P.frame(0xAA, 0x01, int(self.on)), cipher)
        elif head == b"\x33\x01":
            self.on = bool(plain[2])
            self._notify(P.frame(0x33, 0x01), cipher)
        elif head[:1] == b"\x33":
            if head == b"\x33\x04":
                self.brightness = plain[2]
            self._notify(P.frame(*head), cipher)

    def sent(self, head):
        return [f for f in self.written if f[:2] == head]


def target(lamp_id="A1B2", encrypted=True):
    return DiscoveredLight(id=lamp_id, name=P.NAME_PREFIX + lamp_id,
                           address=f"AA:BB:CC:DD:{lamp_id[:2]}:{lamp_id[2:]}", rssi=-50,
                           encrypted=encrypted)


def light(fake, lamp_id="A1B2"):
    return Light(target(lamp_id, fake.encrypted), ack_timeout=0.1, client_factory=fake.factory)


class LightTests(unittest.IsolatedAsyncioTestCase):
    async def test_handshake_then_commands_use_the_session_key(self):
        fake = FakeLamp()
        async with light(fake) as l:
            await l.set_power(True)
            await l.set_brightness(40)
            self.assertTrue(await l.get_power())
        self.assertTrue(fake.on)
        self.assertEqual(fake.brightness, 40)
        self.assertEqual(fake.disconnects, 1)

    async def test_lost_confirmation_still_uses_session_key(self):
        fake = FakeLamp(ignore={b"\xe7\x02"})
        async with light(fake) as lamp:
            await lamp.set_power(True)
        self.assertTrue(fake.on)

    async def test_invalid_encrypted_acks_do_not_confirm_commands(self):
        fake = FakeLamp(ignore={P.keep_alive()[:2]})
        async with light(fake) as lamp:
            fake._notify(P.power(True), fake._cipher)
            fake._notify(P.keep_alive()[:-1] + b"\x00", fake._cipher)
            fake._notify(P.keep_alive()[:2], fake._cipher)
            self.assertIsNone(await lamp.send(P.keep_alive()))

    async def test_reconnect_requests_a_new_key(self):
        fake = FakeLamp()
        lamp = light(fake)
        async with lamp:
            await lamp.set_power(True)
        async with lamp:
            self.assertTrue(await lamp.get_power())
        self.assertEqual(len(fake.sent(b"\xe7\x01")), 2)

    async def test_concurrent_calls_share_one_connection(self):
        fake = FakeLamp()
        async with light(fake) as lamp:
            await asyncio.gather(lamp.set_power(True), lamp.set_brightness(45))
        self.assertTrue(fake.on)
        self.assertEqual(fake.brightness, 45)

    async def test_corrupt_and_truncated_replies_do_not_confirm_power(self):
        fake = FakeLamp(encrypted=False, ignore={P.keep_alive()[:2]})
        async with light(fake) as lamp:
            fake._notify(P.keep_alive()[:2], None)
            fake._notify(P.keep_alive()[:-1] + b"\x00", None)
            with self.assertRaises(NoAcknowledgement):
                await lamp.get_power()

    async def test_plain_channel_skips_the_handshake(self):
        fake = FakeLamp(encrypted=False)
        async with light(fake) as l:
            await l.set_power(True)
        self.assertEqual(fake.sent(b"\xe7\x01"), [])
        self.assertTrue(fake.on)

    async def test_repeated_identical_commands_each_get_their_own_ack(self):
        fake = FakeLamp(repeats=3)
        async with light(fake) as l:
            for _ in range(4):
                await l.set_power(False)  # identical frames, identical (repeated) replies
                await asyncio.sleep(0.01)  # let late retransmits arrive between commands
        self.assertEqual(len(fake.sent(b"\x33\x01")), 4)

    async def test_missing_ack_raises(self):
        fake = FakeLamp(ignore={b"\x33\x04"})
        async with light(fake) as l:
            await l.set_power(True)
            with self.assertRaises(NoAcknowledgement):
                await l.set_brightness(50)
            with self.assertRaises(NoAcknowledgement):
                await l.apply({"kelvin": 4000, "brightness": 50})
        self.assertFalse(fake.is_connected)

    async def test_connection_failure_raises_and_cleans_up(self):
        fake = FakeLamp(fail_connect=True)
        with self.assertRaises(ConnectionFailed):
            async with light(fake):
                self.fail("should not get here")

    async def test_no_session_key_disconnects(self):
        fake = FakeLamp(no_session=True)
        l = Light(target(), client_factory=fake.factory)
        l_connect = l.connect()
        with self.assertRaises(ConnectionFailed):
            await asyncio.wait_for(l_connect, 10)
        self.assertEqual(fake.disconnects, 1)
        self.assertFalse(l.connected)

    async def test_error_inside_block_still_disconnects(self):
        fake = FakeLamp()
        with self.assertRaises(RuntimeError):
            async with light(fake):
                raise RuntimeError("boom")
        self.assertEqual(fake.disconnects, 1)

    async def test_out_of_range_values_raise_before_sending(self):
        fake = FakeLamp()
        async with light(fake) as l:
            with self.assertRaises(ValueError):
                await l.set_white(9000)
            with self.assertRaises(ValueError):
                await l.set_brightness(0)
            with self.assertRaises(ValueError):
                await l.set_brightness(100.1)
            with self.assertRaises(ValueError):
                await l.set_white(10**400)
            with self.assertRaises(ValueError):
                await l.set_color(0, 256, 0)
        self.assertEqual(fake.sent(b"\x33\x05") + fake.sent(b"\x33\x04"), [])


class CliTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = os.path.join(self.tmp.name, "config.json")
        with open(self.config, "w") as f:
            json.dump({"roles": {"key": "A1B2", "back": "C3D4"}}, f)
        self.fakes = {"A1B2": FakeLamp(), "C3D4": FakeLamp()}

    def tearDown(self):
        self.tmp.cleanup()

    async def cli(self, *argv, fakes=None):
        fakes = self.fakes if fakes is None else fakes

        async def scanner(timeout):
            return [target(i) for i in fakes]

        def factory(device, timeout):
            lamp_id = device.replace(":", "")[-4:]
            return fakes[lamp_id]

        out, err = io.StringIO(), io.StringIO()
        code = await run([*argv, "--config", self.config, "--ack-timeout", "0.1"]
                         if argv[0] != "scenes" else list(argv),
                         scanner=scanner, client_factory=factory, out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    async def test_scenes_lists_every_scene(self):
        code, out, _ = await self.cli("scenes")
        self.assertEqual(code, 0)
        self.assertIn("tungsten", out)

    async def test_actions_require_an_explicit_target(self):
        code, _, err = await self.cli("on")
        self.assertEqual(code, 2)
        self.assertIn("--all", err)
        self.assertFalse(any(f.written for f in self.fakes.values()))

    async def test_role_selects_one_lamp(self):
        code, out, _ = await self.cli("white", "3200", "--lamp", "key")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.fakes["A1B2"].on)
        self.assertEqual(self.fakes["C3D4"].written, [])

    async def test_unknown_lamp_fails_without_touching_others(self):
        code, _, err = await self.cli("off", "--lamp", "FFFF")
        self.assertEqual(code, 1)
        self.assertIn("not found", err)
        code, _, err = await self.cli("off", "--lamp", "kitchen")
        self.assertEqual(code, 2)
        self.assertFalse(any(f.written for f in self.fakes.values()))

    async def test_missing_ack_gives_nonzero_status(self):
        self.fakes["C3D4"].ignore = {b"\x33\x01"}
        code, out, _ = await self.cli("on", "--all")
        self.assertEqual(code, 1)
        self.assertIn("C3D4", out)
        self.assertTrue(self.fakes["A1B2"].on)

    async def test_connection_failure_gives_nonzero_status(self):
        self.fakes["A1B2"].fail_connect = True
        code, out, _ = await self.cli("state", "--all")
        self.assertEqual(code, 1)
        self.assertIn("error", out)

    async def test_scene_uses_roles(self):
        code, _, _ = await self.cli("scene", "backlit", "--all")
        self.assertEqual(code, 0)
        self.assertFalse(self.fakes["A1B2"].on)  # "key": the scene's default, off
        self.assertTrue(self.fakes["C3D4"].on)  # "back": daylight white
        self.assertEqual(len(self.fakes["C3D4"].sent(b"\x33\x05")), 1)

    async def test_bad_values_are_usage_errors(self):
        for argv in (("color", "red", "--all"), ("brightness", "0", "--all"),
                     ("white", "9000", "--all"), ("scene", "nope", "--all")):
            code, _, _ = await self.cli(*argv)
            self.assertEqual(code, 2, argv)
        self.assertFalse(any(f.written for f in self.fakes.values()))

    async def test_cycle_runs_every_scene(self):
        code, out, _ = await self.cli("cycle", "--hold", "0", "--lamp", "key")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count("scene "), 12)


class VersionTests(unittest.TestCase):
    def test_version_flag_prints_the_package_version(self):
        from govee_h6076 import __version__
        from govee_h6076.cli import parser

        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as exit_:
            parser().parse_args(["--version"])
        self.assertEqual(exit_.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), f"govee-h6076 {__version__}")


if __name__ == "__main__":
    unittest.main()

