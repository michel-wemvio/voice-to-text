"""Mic-selection workflow: no GUI, real microphone, clipboard or settings writes."""
import sys
import threading
import types
import unittest
from unittest.mock import Mock, patch

import voicerecord as vr


class MicrophoneRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.dialog = types.SimpleNamespace(RETRY=object(), choose_microphone=Mock())
        patches = [
            patch.dict(sys.modules, {"microphone_dialog": self.dialog}),
            patch.object(vr.engine, "available_input_devices", return_value=["Microphone B"]),
            patch.object(vr.engine, "resolve_input_device", return_value=1),
            patch.object(vr.S, "save_input_device"),
            patch.object(vr.C, "capture_focus", return_value=(11, 12)),
        ]
        self.mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.app = vr.VoiceRecorder(None)
        self.addCleanup(self.app.close)

    def wait_dialog(self):
        self.app._mic_selection_thread.join(2)
        self.assertFalse(self.app._mic_selection_thread.is_alive())

    def test_failed_open_offers_selection_then_waits_for_fresh_hotkey(self):
        self.dialog.choose_microphone.return_value = "Microphone B"
        with patch.object(vr.engine, "open_input_stream", side_effect=[RuntimeError("gone"), Mock(active=True)]) as opening:
            self.app.toggle()
            self.wait_dialog()
            self.mocks[3].assert_called_once_with("Microphone B")
            self.assertFalse(self.app.recording)
            self.assertEqual(opening.call_count, 1)
            self.app.toggle()
            self.assertTrue(self.app.recording)

    def test_cancel_does_not_change_microphone_or_start_recording(self):
        self.dialog.choose_microphone.return_value = None
        self.app._request_microphone_selection()
        self.wait_dialog()
        self.mocks[3].assert_not_called()
        self.assertFalse(self.app.recording)

    def test_retry_refreshes_list_and_persistent_save_error_stays_visible(self):
        self.dialog.choose_microphone.side_effect = [self.dialog.RETRY, "Microphone B", None]
        self.mocks[3].side_effect = OSError("read only")
        self.app._request_microphone_selection()
        self.wait_dialog()
        self.assertEqual(self.mocks[1].call_count, 3)
        self.assertIn("gespeichert", self.dialog.choose_microphone.call_args.kwargs["message"])
        self.assertFalse(self.app.recording)

    def test_only_one_dialog_and_no_save_after_quit(self):
        entered, released = threading.Event(), threading.Event()
        def choose(*args, **kwargs):
            entered.set()
            released.wait(2)
            return "Microphone B"
        self.dialog.choose_microphone.side_effect = choose
        self.app._request_microphone_selection()
        self.assertTrue(entered.wait(1))
        with patch.object(vr.engine, "open_input_stream") as opening:
            self.app._request_microphone_selection()
            self.app.toggle()
            opening.assert_not_called()
        self.app.close()
        self.assertTrue(self.app._dialog_cancel.is_set())
        released.set()
        self.wait_dialog()
        self.dialog.choose_microphone.assert_called_once()
        self.mocks[3].assert_not_called()


if __name__ == "__main__":
    unittest.main()
