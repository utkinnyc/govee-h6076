"""Frames, cipher, scenes and config. No Bluetooth needed."""

import json
import os
import tempfile
import unittest
from unittest import mock

from govee_h6076 import protocol as P
from govee_h6076.config import ConfigError, load_roles, validate_roles
from govee_h6076.scenes import SCENES, lamp_setting, setting_frames

# Fictional lamp ids, used only in tests and examples.
ROLES = {"key": "A1B2", "fill": "C3D4", "back": "E5F6", "far": "0A0B"}


class Frames(unittest.TestCase):
    def test_keep_alive_matches_the_documented_frame(self):
        self.assertEqual(P.keep_alive().hex(), "aa010000000000000000000000000000000000ab")

    def test_every_frame_is_20_bytes_with_xor_checksum(self):
        for f in (P.power(True), P.power(False), P.brightness(50), P.color(1, 2, 3), P.white(4000),
                  P.handshake(1), P.handshake(2)):
            self.assertEqual(len(f), 20)
            x = 0
            for b in f[:19]:
                x ^= b
            self.assertEqual(f[19], x)

    def test_color_puts_the_seven_segment_mask_at_bytes_12_13(self):
        self.assertEqual(P.color(255, 0, 0).hex(), "33051501ff000000000000007f000000000000a2")

    def test_white_sends_kelvin_big_endian_after_constant_white(self):
        f = P.white(5600)
        self.assertEqual(f[:7].hex(), "33051501ffffff")
        self.assertEqual(int.from_bytes(f[7:9], "big"), 5600)
        self.assertEqual(f[12:14], bytes([0x7F, 0x00]))

    def test_kelvin_is_clamped_to_the_lamp_range_and_rounded(self):
        self.assertEqual(P.clamp_kelvin(1000), 2700)
        self.assertEqual(P.clamp_kelvin(9000), 6500)
        self.assertEqual(P.clamp_kelvin(5649), 5600)

    def test_brightness_never_sends_zero(self):
        # 0% is not "off" on these lamps; off is the power frame.
        self.assertEqual(P.brightness(0)[2], 1)
        self.assertEqual(P.brightness(250)[2], 100)

    def test_raw_packet_preserves_truncation_and_byte_validation(self):
        self.assertEqual(P.frame(*range(19), 999), bytes(range(19)) + b"\x13")
        for fn in (lambda: P.frame(-1), lambda: P.color(0, 256, 0), lambda: P.handshake(256)):
            with self.assertRaises(ValueError):
                fn()

    def test_white_preview_matches_every_supported_temperature(self):
        for k in range(2700, 6501, 100):
            self.assertEqual(P.white(kelvin=k)[9:12], bytes(P.kelvin_preview(k)))

    def test_preview_is_not_rounded_or_clamped_to_the_device_range(self):
        self.assertEqual(P.kelvin_preview(1000), (255, 67, 0))
        self.assertEqual(P.kelvin_preview(5651), (255, 240, 226))
        self.assertEqual(P.kelvin_preview(9000), (209, 222, 255))
        with self.assertRaises(ValueError):
            P.kelvin_preview(0)

    def test_numeric_coercion_and_extreme_inputs(self):
        self.assertEqual(P.brightness(percent=48.9), P.brightness(48))
        self.assertEqual(P.brightness(10**100), P.brightness(100))
        self.assertEqual(P.white(-(10**100)), P.white(2700))
        self.assertEqual(P.clamp_kelvin(kelvin=5650), 5700)

    def test_handshake_includes_random_filler(self):
        with mock.patch.object(P.os, "urandom", return_value=bytes(range(17))):
            self.assertEqual(P.handshake(step=2), P.frame(0xe7, 2, *range(17)))

    def test_parse_rgb(self):
        self.assertEqual(P.parse_rgb("#ff8000"), (255, 128, 0))
        for bad in ("fff", "ff80001", "zzzzzz"):
            with self.assertRaises(ValueError):
                P.parse_rgb(bad)


class Cipher(unittest.TestCase):
    def test_whole_block_is_aes_ecb_fips197(self):
        c = P.FrameCipher(bytes(range(16)))
        self.assertEqual(c.encrypt(bytes.fromhex("00112233445566778899aabbccddeeff")).hex(),
                         "69c4e0d86a7b0430d8cdb78070b4c55a")

    def test_remainder_is_rc4_with_the_same_key(self):
        c = P.FrameCipher(P.PRE_SHARED_KEY)
        self.assertEqual(c.encrypt(bytes([0xE7, 0x01, 0x02, 0x03])).hex(), "8fef425c")

    def test_twenty_byte_frame_round_trips(self):
        c = P.FrameCipher(P.PRE_SHARED_KEY)
        f = bytes(range(20))
        self.assertEqual(c.decrypt(c.encrypt(f)), f)

    def test_cipher_preserves_block_boundary_and_resets_each_frame(self):
        cipher = P.FrameCipher(bytes(range(16)))
        plain = bytes(range(33))
        wire = bytes.fromhex("0a940bb5416ef045f1c39458c653ea5a07feef74e1d5036e900eee118e949293c9")
        self.assertEqual(cipher.encrypt(plain), wire)
        self.assertEqual(cipher.decrypt(wire), plain)
        for length in range(34):
            self.assertEqual(cipher.decrypt(cipher.encrypt(plain[:length])), plain[:length])


class Scenes(unittest.TestCase):
    def test_role_overrides_the_all_entry(self):
        s = SCENES["mixed"]
        self.assertEqual(lamp_setting(s, "A1B2", ROLES)["kelvin"], 2700)
        self.assertEqual(lamp_setting(s, "0A0B", ROLES)["kelvin"], 6500)

    def test_lamp_ids_match_case_insensitively(self):
        self.assertEqual(lamp_setting(SCENES["backlit"], "e5f6", ROLES)["brightness"], 100)

    def test_unmapped_lamp_gets_the_default(self):
        self.assertEqual(lamp_setting(SCENES["backlit"], "FFFF", ROLES), {"on": False})

    def test_off_setting_sends_only_power_off(self):
        self.assertEqual(setting_frames({"on": False}), [P.power(False)])

    def test_every_scene_builds_frames_for_every_role(self):
        for name, scene in SCENES.items():
            for lamp in ROLES.values():
                frames = setting_frames(lamp_setting(scene, lamp, ROLES))
                self.assertTrue(frames, name)
                self.assertTrue(all(len(f) == 20 for f in frames), name)


class Config(unittest.TestCase):
    def test_roles_are_validated_and_upper_cased(self):
        self.assertEqual(validate_roles({"key": "a1b2"}), {"key": "A1B2"})
        for bad in ({"key": "nope"}, {"A1B2": "C3D4"}, {"key": "A1B2", "fill": "a1b2"}, ["x"]):
            with self.assertRaises(ConfigError):
                validate_roles(bad)

    def test_missing_default_config_means_no_roles(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}, clear=False):
            os.environ.pop("GOVEE_H6076_CONFIG", None)
            self.assertEqual(load_roles(), {})

    def test_explicit_config_must_exist_and_parse(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ConfigError):
                load_roles(os.path.join(d, "missing.json"))
            p = os.path.join(d, "c.json")
            with open(p, "w") as f:
                json.dump({"roles": ROLES}, f)
            self.assertEqual(load_roles(p), ROLES)
            with open(p, "w") as f:
                f.write("{not json")
            with self.assertRaises(ConfigError):
                load_roles(p)


if __name__ == "__main__":
    unittest.main()
