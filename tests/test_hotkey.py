import unittest

import voicerecord as vr


class HotkeyTests(unittest.TestCase):
    def test_f13_repeat_and_release(self):
        fired = []
        matcher = vr._HotkeyMatcher("<f13>", lambda: fired.append(True))
        matcher.press(vr.keyboard.Key.f13)
        matcher.press(vr.keyboard.Key.f13)
        self.assertEqual(len(fired), 1)
        matcher.release(vr.keyboard.Key.f13)
        matcher.press(vr.keyboard.KeyCode.from_vk(124))
        self.assertEqual(len(fired), 2)

    def test_character_hotkey_accepts_real_windows_keycode(self):
        fired = []
        matcher = vr._HotkeyMatcher("<ctrl>+a", lambda: fired.append(True))
        matcher.press(vr.keyboard.Key.ctrl_l)
        matcher.press(vr.keyboard.KeyCode(char="a", vk=65))
        self.assertEqual(len(fired), 1)


class UserTypingTrackingTests(unittest.TestCase):
    """Only Michel's real typing blocks a late auto-paste (Audit 14.10.2026)."""

    WM_KEYDOWN = 0x0100

    def setUp(self):
        from unittest import mock
        vr.C._last_user_key = 0.0
        self.addCleanup(setattr, vr.C, "_last_user_key", 0.0)
        with mock.patch.object(vr.threading, "Thread"):
            self.listener = vr.make_hotkey_listener("<f13>", lambda: None)
        p = mock.patch.object(self.listener, "suppress_event")
        p.start()
        self.addCleanup(p.stop)

    def _key(self, vk, flags=0):
        from types import SimpleNamespace
        from unittest import mock
        with mock.patch.object(vr.threading, "Thread"):
            self.listener._event_filter(self.WM_KEYDOWN, SimpleNamespace(vkCode=vk, flags=flags))

    def test_real_key_counts_as_typing(self):
        self._key(65)   # "A" von der echten Tastatur
        self.assertGreater(vr.C._last_user_key, 0.0)

    def test_injected_key_does_not_count(self):
        self._key(65, flags=0x10)   # Stream Deck / eigenes Strg+V
        self.assertEqual(vr.C._last_user_key, 0.0)

    def test_trigger_key_does_not_count(self):
        self._key(124)   # F13 selbst
        self.assertEqual(vr.C._last_user_key, 0.0)


if __name__ == "__main__":
    unittest.main()
