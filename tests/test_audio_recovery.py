"""Regressionen am Geraete-/Aufnahmeweg, ohne echtes Mikrofon oder Eingaben."""
import unittest
from unittest.mock import Mock, patch

import record_test as engine
import voicerecord as vr


DEVICES = [
    {"name": "Mikrofon (RODECaster Duo Chat)", "hostapi": 0, "max_input_channels": 2},
    {"name": "Mikrofon (RODECaster Duo Chat)", "hostapi": 1, "max_input_channels": 2},
]
APIS = [{"name": "Windows DirectSound"}, {"name": "Windows WASAPI"}]


class DeviceSelectionTests(unittest.TestCase):
    @patch.object(engine.sd, "query_hostapis", return_value=APIS)
    @patch.object(engine.sd, "query_devices", return_value=DEVICES)
    def test_device_picker_lists_each_wasapi_microphone_once(self, *_):
        self.assertEqual(engine.available_input_devices(), ["Mikrofon (RODECaster Duo Chat)"])

    @patch.object(engine.sd, "query_hostapis", return_value=APIS)
    @patch.object(engine.sd, "query_devices", return_value=DEVICES)
    def test_live_setting_is_used_for_next_resolution(self, *_):
        with patch.object(engine.S, "get", return_value="not connected"):
            with self.assertRaises(RuntimeError):
                engine.resolve_input_device()

    @patch.object(engine.sd, "query_hostapis", return_value=APIS)
    @patch.object(engine.sd, "query_devices", return_value=[DEVICES[1], DEVICES[1]])
    def test_identically_named_devices_are_not_silently_selected(self, *_):
        self.assertEqual(engine.available_input_devices(), [])
        with self.assertRaises(RuntimeError):
            engine.resolve_input_device("Mikrofon (RODECaster Duo Chat)")

    @patch.object(engine.sd, "query_hostapis", return_value=APIS)
    @patch.object(engine.sd, "query_devices", return_value=DEVICES)
    def test_prefers_shared_wasapi_for_named_microphone(self, *_):
        self.assertEqual(engine.resolve_input_device("RODECaster Duo Chat"), 1)

    @patch.object(engine.sd, "query_devices", return_value=[])
    def test_missing_named_microphone_never_records_another_device(self, *_):
        with self.assertRaises(RuntimeError):
            engine.resolve_input_device("RODECaster Duo Chat")


class RecordingRecoveryTests(unittest.TestCase):
    def setUp(self):
        selection = patch.object(vr.VoiceRecorder, "_request_microphone_selection", create=True)
        selection.start()
        self.addCleanup(selection.stop)

    def test_persistent_failure_leaves_next_press_usable(self):
        stream = Mock(active=True)
        with patch.object(engine, "resolve_input_device", return_value=0), \
             patch.object(engine.sd, "query_devices", return_value=DEVICES[0]), \
             patch.object(engine.sd, "query_hostapis", return_value=APIS[0]), \
             patch.object(engine.sd, "_terminate"), patch.object(engine.sd, "_initialize"), \
             patch.object(vr.C, "capture_focus", return_value=(11, 12)), \
             patch.object(vr.sd, "InputStream", side_effect=[RuntimeError("gone"),
                                                            RuntimeError("gone"), stream]):
            app = vr.VoiceRecorder(None)
            try:
                app.toggle()
                self.assertFalse(app.recording)
                self.assertIsNone(app.stream)
                app.toggle()
                self.assertTrue(app.recording)
            finally:
                app.close()

    def test_failed_stream_start_closes_before_retry(self):
        first, second = Mock(active=True), Mock(active=True)
        first.start.side_effect = RuntimeError("device reset at start")
        with patch.object(engine, "resolve_input_device", return_value=0), \
             patch.object(engine.sd, "query_devices", return_value=DEVICES[0]), \
             patch.object(engine.sd, "query_hostapis", return_value=APIS[0]), \
             patch.object(engine.sd, "_terminate"), patch.object(engine.sd, "_initialize"), \
             patch.object(vr.C, "capture_focus", return_value=(11, 12)), \
             patch.object(vr.sd, "InputStream", side_effect=[first, second]):
            app = vr.VoiceRecorder(None)
            try:
                app.toggle()
                first.close.assert_called_once()
                self.assertTrue(app.recording)
            finally:
                app.close()

    def test_driver_failure_is_recovered_without_losing_next_hotkey(self):
        stream = Mock()
        with patch.object(engine, "resolve_input_device", return_value=0), \
             patch.object(engine.sd, "query_devices", return_value=DEVICES[0]), \
             patch.object(engine.sd, "query_hostapis", return_value=APIS[0]), \
             patch.object(engine.sd, "_terminate"), patch.object(engine.sd, "_initialize"), \
             patch.object(vr.C, "capture_focus", return_value=(11, 12)), \
             patch.object(vr.sd, "InputStream", side_effect=[RuntimeError("stale driver"), stream]):
            app = vr.VoiceRecorder(None)
            app.toggle()
            self.assertTrue(app.recording, "F13 must recover the failed microphone open")
            app.toggle()
            self.assertFalse(app.recording)
            self.assertIsNone(app.stream)
            stream.close.assert_called_once()
            app.close()


if __name__ == "__main__":
    unittest.main()
