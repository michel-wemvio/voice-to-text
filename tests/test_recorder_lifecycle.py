"""Public recorder toggles with fake hardware and transcription; no real paste."""
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np
import voicerecord as vr


class RecorderLifecycleTests(unittest.TestCase):
    def setUp(self):
        selection = patch.object(vr.VoiceRecorder, "_request_microphone_selection", create=True)
        selection.start()
        self.addCleanup(selection.stop)

    def test_device_status_error_stops_and_next_hotkey_can_record(self):
        closed = threading.Event()

        class LostStream:
            stop = Mock()
            close = Mock(side_effect=closed.set)

            @property
            def active(self):
                raise RuntimeError("device vanished")

        first, second = LostStream(), Mock(active=True)
        with patch.object(vr.engine, "open_input_stream", side_effect=[first, second]), \
             patch.object(vr.C, "capture_focus", return_value=(11, 12)):
            app = vr.VoiceRecorder(None)
            try:
                app.toggle()
                self.assertTrue(closed.wait(1), "Device loss must close the stream automatically")
                self.assertFalse(app.recording)
                self.assertIsNone(app.stream)
                app.toggle()
                self.assertTrue(app.recording)
            finally:
                app.close()

    def test_first_transcript_keeps_its_target_and_new_recording_indicator(self):
        entered, release, pasted = threading.Event(), threading.Event(), threading.Event()
        destinations = []

        def transcribe(model, audio):
            entered.set()
            release.wait(3)
            return "Probe", None

        def paste(**kwargs):
            destinations.append(kwargs["target"])
            pasted.set()
            return True

        def open_stream(callback):
            callback(np.ones((16000, 1), dtype=np.float32) * .02, 16000, None, None)
            return Mock(active=True)

        with patch.object(vr.engine, "open_input_stream", side_effect=open_stream), \
             patch.object(vr.engine, "transcribe_audio", side_effect=transcribe), \
             patch.object(vr.C, "capture_focus", side_effect=[(11, 12), (21, 22)]), \
             patch.object(vr.C, "set_clipboard", return_value=True), \
             patch.object(vr.C, "paste", side_effect=paste), \
             patch.object(vr, "PASTE_DELAY", 0):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            app.toggle()
            app.toggle()
            self.assertTrue(entered.wait(2))
            app.toggle()
            app.overlay.reset_mock()
            release.set()
            self.assertTrue(pasted.wait(2))
            app.jobs.join()
            self.assertEqual(destinations, [(11, 12)])
            self.assertTrue(app.recording)
            app.overlay.clear.assert_not_called()
            app.frames = []
            app.toggle()

    def test_stop_failure_still_closes_stream_and_allows_next_start(self):
        first, second = Mock(), Mock()
        first.stop.side_effect = RuntimeError("device unplugged")
        with patch.object(vr.engine, "open_input_stream", side_effect=[first, second]), \
             patch.object(vr.C, "capture_focus", return_value=(11, 12)):
            app = vr.VoiceRecorder(None)
            app.toggle()
            app.toggle()
            first.close.assert_called_once()
            self.assertFalse(app.recording)
            app.toggle()
            self.assertTrue(app.recording)
            app.toggle()


if __name__ == "__main__":
    unittest.main()
