import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mic_booster as mb

SR = 48000


def tone(amp, seconds=0.5, freq=440.0):
    t = np.arange(int(SR * seconds)) / SR
    x = (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    return np.column_stack([x, x])


def run(limiter, signal):
    blocks = [limiter.process(signal[i:i + mb.BLOCK]) for i in range(0, len(signal), mb.BLOCK)]
    return np.concatenate(blocks)


class LimiterTests(unittest.TestCase):
    def test_quiet_signal_gets_full_gain(self):
        lim = mb.Limiter(SR, gain_db=10)
        out = run(lim, tone(0.01))
        ratio = np.abs(out[SR // 4:]).max() / 0.01
        self.assertAlmostEqual(mb.db(ratio), 10.0, delta=0.2)

    def test_never_exceeds_ceiling(self):
        lim = mb.Limiter(SR, gain_db=24, ceiling_db=-1)
        burst = np.concatenate([tone(0.001, 0.2), tone(0.9, 0.3), tone(0.001, 0.2), tone(0.5, 0.3)])
        out = run(lim, burst)
        self.assertLessEqual(np.abs(out).max(), 10 ** (-1 / 20) + 1e-6)

    def test_limiter_releases_after_loud_part(self):
        lim = mb.Limiter(SR, gain_db=12)
        run(lim, tone(0.9, 0.2))
        self.assertLess(lim.g, 0.5)
        run(lim, tone(0.01, 1.5))
        self.assertGreater(lim.g, 0.99)

    def test_gain_change_is_smoothed(self):
        lim = mb.Limiter(SR, gain_db=0)
        run(lim, tone(0.01, 0.2))
        lim.set_gain_db(12)
        first = lim.process(tone(0.01, 0.01)[: mb.BLOCK])
        self.assertLess(np.abs(first).max(), 0.01 * 10 ** (12 / 20) * 0.7)  # not an instant jump
        out = run(lim, tone(0.01, 0.5))
        self.assertAlmostEqual(mb.db(np.abs(out[-mb.BLOCK * 10:]).max() / 0.01), 12.0, delta=0.3)

    def test_silence_stays_silent(self):
        lim = mb.Limiter(SR, gain_db=20)
        out = lim.process(np.zeros((mb.BLOCK, 2), dtype=np.float32))
        self.assertEqual(np.abs(out).max(), 0.0)


class DeviceNameTests(unittest.TestCase):
    def test_apps_mic_name(self):
        self.assertEqual(mb.apps_mic_name("CABLE Input (VB-Audio Virtual Cable)"), "CABLE Output")
        self.assertEqual(mb.apps_mic_name("Speakers (VB-Audio Virtual Cable)"), "CABLE Output")
        self.assertEqual(mb.apps_mic_name("NGENUITY - Microphone Mix (HyperX Virtual Audio Device)"),
                         "NGENUITY - Microphone")

    def test_resolve_output_prefers_cable(self):
        devs = [(3, "NGENUITY - Microphone Mix (HyperX Virtual Audio Device)"),
                (5, "CABLE In 16ch (VB-Audio Virtual Cable)"),
                (7, "CABLE Input (VB-Audio Virtual Cable)")]
        with mock.patch.object(mb, "wasapi_devices", return_value=devs):
            self.assertEqual(mb.resolve_output(mb.AUTO)[0], 7)  # stereo input preferred over 16ch
        renamed = [devs[0], (8, "Speakers (VB-Audio Virtual Cable)")]
        with mock.patch.object(mb, "wasapi_devices", return_value=renamed):
            self.assertEqual(mb.resolve_output(mb.AUTO)[0], 8)  # Windows' temporary "Speakers" name
        with mock.patch.object(mb, "wasapi_devices", return_value=devs[:1]):
            self.assertEqual(mb.resolve_output(mb.AUTO)[0], 3)
            self.assertIsNone(mb.resolve_output("CABLE Input"))


class AppSettingsTests(unittest.TestCase):
    def test_settings_roundtrip_and_clamp(self):
        import mic_booster_app as app
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            with mock.patch.object(app, "DATA_DIR", d), mock.patch.object(app, "SETTINGS_FILE", path):
                self.assertEqual(app.load_settings()["gain_db"], app.DEFAULTS["gain_db"])
                app.save_settings({"gain_db": 99, "enabled": False, "junk": 1})
                s = app.load_settings()
                self.assertEqual(s["gain_db"], app.GAIN_MAX)
                self.assertFalse(s["enabled"])
                self.assertNotIn("junk", s)

    def test_autostart_file_quotes_paths(self):
        import mic_booster_app as app
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(app, "startup_folder", return_value=d):
                app.set_autostart(True)
                self.assertTrue(app.autostart_enabled())
                with open(app.autostart_path(), encoding="ascii") as f:
                    text = f.read()
                self.assertIn('mic_booster_app.py"" --tray", 0, False', text)
                app.set_autostart(False)
                self.assertFalse(app.autostart_enabled())


class TrayIdentityTests(unittest.TestCase):
    """Other pystray apps all register as pythonw.exe icon 0; ours needs its own identity,
    or Windows moves them together between the taskbar and the hidden (^) area."""

    def make_icon(self, results):
        import pystray
        from pystray._util import win32
        import mic_booster_app as app
        sent = []

        def fake(code, data):
            guid = bytes(data.guidItem) if data.uFlags & win32.NIF_GUID else None
            sent.append((code, data.uID, data.uFlags, guid))
            return results.pop(0) if results else True

        icon = object.__new__(app.tray_icon_class(pystray))
        icon._hwnd, icon._running, icon._icon_handle = None, False, None  # skipped __init__
        return icon, sent, fake, win32, app

    def test_registers_with_its_own_guid(self):
        icon, sent, fake, win32, app = self.make_icon([True, True])
        with mock.patch.object(win32, "Shell_NotifyIcon", side_effect=fake):
            icon._message(win32.NIM_ADD, win32.NIF_TIP, szTip="Mic Booster")
            icon._message(win32.NIM_MODIFY, win32.NIF_TIP, szTip="changed")
        codes = [s[0] for s in sent]
        self.assertEqual(codes, [win32.NIM_DELETE, win32.NIM_ADD, win32.NIM_MODIFY])  # stale icon removed first
        for _, uid, flags, guid in sent[1:]:
            self.assertEqual(uid, app.TRAY_ICON_ID)
            self.assertTrue(flags & win32.NIF_GUID)
            self.assertEqual(guid, app.TRAY_GUID.bytes_le)

    def test_falls_back_without_guid_if_windows_refuses_it(self):
        icon, sent, fake, win32, app = self.make_icon([True, False])  # delete ok, add-with-GUID fails
        with mock.patch.object(win32, "Shell_NotifyIcon", side_effect=fake):
            icon._message(win32.NIM_ADD, win32.NIF_TIP, szTip="Mic Booster")
            icon._message(win32.NIM_MODIFY, win32.NIF_TIP, szTip="changed")
        self.assertEqual([s[0] for s in sent], [win32.NIM_DELETE, win32.NIM_ADD, win32.NIM_ADD, win32.NIM_MODIFY])
        self.assertIsNone(sent[2][3])  # retried as a plain icon
        self.assertIsNone(sent[3][3])  # and stays plain afterwards


if __name__ == "__main__":
    unittest.main()
