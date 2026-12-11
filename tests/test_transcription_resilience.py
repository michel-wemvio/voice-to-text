"""Slow, failing or overloaded transcription must never leave Michel guessing.

Fake microphone and fake transcription; no real paste, no GPU.
"""
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np
import voicerecord as vr


def _open_stream(callback):
    callback(np.ones((16000, 1), dtype=np.float32) * .02, 16000, None, None)
    return Mock(active=True)


def _warn_texts(overlay):
    return [str(c.args[0]) if c.args else "" for c in overlay.warn.call_args_list]


class TranscriptionResilienceTests(unittest.TestCase):
    def setUp(self):
        for target, attr, value in (
            (vr.VoiceRecorder, "_request_microphone_selection", Mock()),
            (vr.engine, "open_input_stream", Mock(side_effect=_open_stream)),
            (vr.C, "capture_focus", Mock(return_value=(11, 12))),
            (vr.C, "set_clipboard", Mock(return_value=True)),
            (vr, "PASTE_DELAY", 0),
        ):
            p = patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.paste = Mock(return_value=True)
        p = patch.object(vr.C, "paste", self.paste)
        p.start()
        self.addCleanup(p.stop)

    def _record_once(self, app):
        app.toggle()   # start
        app.toggle()   # stop -> job queued

    def test_slow_transcription_shows_delay_hint_then_delivers(self):
        release = threading.Event()

        def slow(model, audio):
            release.wait(3)
            return "Probe", None

        with patch.object(vr.engine, "transcribe_audio", side_effect=slow), \
             patch.object(vr, "SLOW_WARN_SECONDS", 0.05):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            app.tray = Mock()
            try:
                self._record_once(app)
                deadline = threading.Event()
                for _ in range(40):
                    if any("verz" in t for t in _warn_texts(app.overlay)):
                        break
                    deadline.wait(0.05)
                self.assertTrue(any("verz" in t for t in _warn_texts(app.overlay)),
                                "Slow transcription must show a visible delay hint")
                self.assertIn("verz", app.tray.title)
                release.set()
                app.jobs.join()
                self.paste.assert_called_once()
            finally:
                release.set()
                app.close()

    def test_fast_transcription_shows_no_delay_hint(self):
        with patch.object(vr.engine, "transcribe_audio", return_value=("Probe", None)), \
             patch.object(vr, "SLOW_WARN_SECONDS", 0.3):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            try:
                self._record_once(app)
                app.jobs.join()
                threading.Event().wait(0.5)
                self.assertFalse(any("verz" in t for t in _warn_texts(app.overlay)))
            finally:
                app.close()

    def test_one_failure_is_retried_from_memory_and_delivered(self):
        calls = []

        def flaky(model, audio):
            calls.append(len(audio))
            if len(calls) == 1:
                raise RuntimeError("CUDA failed with error out of memory")
            return "Probe", None

        with patch.object(vr.engine, "transcribe_audio", side_effect=flaky), \
             patch.object(vr, "RETRY_DELAY_SECONDS", 0):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            try:
                self._record_once(app)
                app.jobs.join()
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0], calls[1], "Retry must reuse the same audio")
                self.paste.assert_called_once()
                self.assertFalse(any("verloren" in t for t in _warn_texts(app.overlay)))
            finally:
                app.close()

    def test_two_failures_say_dictation_lost_and_next_recording_works(self):
        with patch.object(vr.engine, "transcribe_audio",
                          side_effect=RuntimeError("CUDA failed")), \
             patch.object(vr, "RETRY_DELAY_SECONDS", 0):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            try:
                self._record_once(app)
                app.jobs.join()
                self.assertTrue(any("verloren" in t for t in _warn_texts(app.overlay)))
                self.assertEqual(app._pending_jobs, 0)
                self.paste.assert_not_called()
                app.toggle()
                self.assertTrue(app.recording, "Next F13 must start a new recording")
            finally:
                app.close()

    def test_rejected_recording_while_overloaded_is_visible(self):
        app = vr.VoiceRecorder(None)
        app.overlay = Mock()
        try:
            app._pending_jobs = 2
            app.toggle()
            self.assertFalse(app.recording)
            self.assertTrue(any("warten" in t for t in _warn_texts(app.overlay)),
                            "Refused F13 must be visible, not only in the log")
        finally:
            app._pending_jobs = 0
            app.close()

    def test_refused_auto_paste_tells_michel_to_press_ctrl_v(self):
        self.paste.return_value = False
        with patch.object(vr.engine, "transcribe_audio", return_value=("Probe", None)):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            try:
                self._record_once(app)
                app.jobs.join()
                kwargs = self.paste.call_args.kwargs
                self.assertIsNotNone(kwargs.get("typed_after"),
                                     "Auto-Paste must know when the recording stopped")
                self.assertFalse(kwargs.get("force_focus", False),
                                 "Auto-Paste must never force a window to the front")
                self.assertTrue(any("Strg+V" in t for t in _warn_texts(app.overlay)))
            finally:
                app.close()

    def test_overlay_failure_on_stop_still_transcribes(self):
        done = threading.Event()

        def transcribe(model, audio):
            done.set()
            return "Probe", None

        with patch.object(vr.engine, "transcribe_audio", side_effect=transcribe):
            app = vr.VoiceRecorder(None)
            app.overlay = Mock()
            app.overlay.processing.side_effect = RuntimeError("tk gone")
            try:
                self._record_once(app)
                self.assertTrue(done.wait(2), "Overlay error must not drop the dictation")
                app.jobs.join()
            finally:
                app.close()


class ReviewTempFileTests(unittest.TestCase):
    def test_failed_review_start_leaves_no_dictation_file(self):
        import os
        import tempfile
        created = []
        real_mkstemp = tempfile.mkstemp

        def spy(*args, **kwargs):
            fd, path = real_mkstemp(*args, **kwargs)
            created.append(path)
            return fd, path

        app = vr.VoiceRecorder(None)
        try:
            with patch.object(vr.tempfile, "mkstemp", side_effect=spy),                  patch.object(vr.subprocess, "Popen", side_effect=OSError("kein pythonw")):
                app._open_review("rm -rf geheim")
            self.assertEqual(len(created), 1)
            self.assertFalse(os.path.exists(created[0]),
                             "Diktat darf nicht im Temp-Ordner liegen bleiben")
        finally:
            app.close()


if __name__ == "__main__":
    unittest.main()
