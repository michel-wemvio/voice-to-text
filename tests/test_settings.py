"""Regression tests for loading VoiceRecord settings from editable files."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pynput import keyboard

import vrsettings


class LoadSettingsTests(unittest.TestCase):
    def load_from(self, directory, filename="settings.json"):
        vrsettings._cache = None
        with patch.object(vrsettings, "_base_dir", return_value=str(directory)):
            with contextlib.redirect_stdout(io.StringIO()):
                return vrsettings.load_settings(force=True)

    def write_settings(self, directory, content, filename="settings.json"):
        path = Path(directory, filename)
        path.write_text(content, encoding="utf-8")
        return path

    def test_uses_safe_defaults_for_out_of_range_and_non_finite_numbers(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({
                "beam_size": -1,
                "silence_seconds": -2,
                "silence_rms": float("nan"),
                "min_record_seconds": float("inf"),
            }))

            settings = self.load_from(directory)

        self.assertEqual(settings["beam_size"], vrsettings.DEFAULTS["beam_size"])
        self.assertEqual(settings["silence_seconds"], vrsettings.DEFAULTS["silence_seconds"])
        self.assertEqual(settings["silence_rms"], vrsettings.DEFAULTS["silence_rms"])
        self.assertEqual(settings["min_record_seconds"], vrsettings.DEFAULTS["min_record_seconds"])

    def test_uses_safe_defaults_for_values_beyond_numeric_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({
                "beam_size": 10 ** 1000,
                "silence_seconds": 30.1,
                "silence_rms": 1.01,
                "min_record_seconds": 0.09,
            }))

            settings = self.load_from(directory)

        for key in ("beam_size", "silence_seconds", "silence_rms", "min_record_seconds"):
            self.assertEqual(settings[key], vrsettings.DEFAULTS[key])

    def test_rejects_integer_too_large_to_convert_to_float(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({
                "silence_seconds": 10 ** 1000,
            }))

            settings = self.load_from(directory)

        self.assertEqual(settings["silence_seconds"], vrsettings.DEFAULTS["silence_seconds"])

    def test_rejects_empty_or_unknown_hotkeys_and_blank_model_names(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({
                "hotkey": "<not_a_real_key>",
                "model_name": "   ",
                "model_fallback": "",
            }))

            settings = self.load_from(directory)

        self.assertEqual(settings["hotkey"], "<f13>")
        self.assertEqual(settings["model_name"], "large-v3")
        self.assertEqual(settings["model_fallback"], "large-v3-turbo")

    def test_empty_hotkey_uses_f13_default(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({"hotkey": ""}))

            settings = self.load_from(directory)

        self.assertEqual(settings["hotkey"], "<f13>")

    def test_loaded_hotkeys_are_accepted_by_product_parser(self):
        cases = (
            ("<CTRL>+a", "<ctrl>+a"),
            ("<ctrl>+<CTRL>+a", "<ctrl>+a"),
            ("\x01", "<f13>"),
        )
        for configured, expected in cases:
            with self.subTest(configured=repr(configured)), tempfile.TemporaryDirectory() as directory:
                self.write_settings(directory, json.dumps({"hotkey": configured}))

                settings = self.load_from(directory)

            self.assertEqual(settings["hotkey"], expected)
            keyboard.HotKey.parse(settings["hotkey"])

    def test_accepts_valid_hotkey_and_numeric_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, json.dumps({
                "hotkey": " <ctrl>+<alt>+<space> ",
                "beam_size": 10,
                "silence_seconds": 0.1,
                "silence_rms": 1,
                "min_record_seconds": 600,
                "model_name": "  large-v3  ",
            }))

            settings = self.load_from(directory)

        self.assertEqual(settings["hotkey"], "<ctrl>+<alt>+<space>")
        self.assertEqual(settings["beam_size"], 10)
        self.assertEqual(settings["silence_seconds"], 0.1)
        self.assertEqual(settings["silence_rms"], 1.0)
        self.assertEqual(settings["min_record_seconds"], 600.0)
        self.assertEqual(settings["model_name"], "large-v3")

    def test_reads_utf8_bom_and_applies_local_override(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_settings(directory, '{"hotkey": "<f13>", "beam_size": 1}',
                                filename="settings.json")
            Path(directory, "settings.local.json").write_text(
                '{"beam_size": 5}', encoding="utf-8-sig")

            settings = self.load_from(directory)

        self.assertEqual(settings["hotkey"], "<f13>")
        self.assertEqual(settings["beam_size"], 5)

    def test_defaults_match_current_f13_and_mouse_off_settings(self):
        self.assertEqual(vrsettings.DEFAULTS["hotkey"], "<f13>")
        self.assertIsNone(vrsettings.DEFAULTS["mouse_button"])


class SaveInputDeviceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)
        self.base_dir = patch.object(vrsettings, "_base_dir", return_value=str(self.directory))
        self.base_dir.start()
        self.addCleanup(self.base_dir.stop)
        vrsettings._cache = None

    @property
    def local_path(self):
        return self.directory / vrsettings.LOCAL_SETTINGS_FILE

    def test_saves_new_device_without_changing_existing_local_fields(self):
        original = {
            "input_device": "Old microphone",
            "hotkey": "<f13>",
            "custom_extension": {"keep": True},
        }
        self.local_path.write_text(json.dumps(original), encoding="utf-8")
        loaded = vrsettings.load_settings(force=True)

        result = vrsettings.save_input_device("New microphone")

        self.assertIsNone(result)
        saved = json.loads(self.local_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {**original, "input_device": "New microphone"})
        self.assertEqual(loaded["input_device"], "New microphone")

    def test_loaded_settings_expose_saved_device(self):
        self.local_path.write_text('{"input_device": "Old microphone"}', encoding="utf-8")
        vrsettings.load_settings(force=True)

        vrsettings.save_input_device("New microphone")

        self.assertEqual(vrsettings.load_settings()["input_device"], "New microphone")

    def test_creates_local_settings_when_no_override_exists(self):
        vrsettings.load_settings(force=True)

        vrsettings.save_input_device("New microphone")

        self.assertEqual(json.loads(self.local_path.read_text(encoding="utf-8")),
                         {"input_device": "New microphone"})
        self.assertEqual(vrsettings.load_settings()["input_device"], "New microphone")

    def test_replace_failure_preserves_file_and_cache(self):
        original_text = '{"input_device": "Old microphone", "hotkey": "<f13>"}'
        self.local_path.write_text(original_text, encoding="utf-8")
        loaded = vrsettings.load_settings(force=True)

        with patch.object(vrsettings.os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                vrsettings.save_input_device("New microphone")

        self.assertEqual(self.local_path.read_text(encoding="utf-8"), original_text)
        self.assertEqual(loaded["input_device"], "Old microphone")
        self.assertEqual(vrsettings.load_settings()["input_device"], "Old microphone")
        self.assertEqual(list(self.directory.glob(".settings.local.json.*.tmp")), [])

    def test_invalid_json_is_preserved_and_save_fails(self):
        original_text = '{invalid json'
        self.local_path.write_text(original_text, encoding="utf-8")

        with self.assertRaises(ValueError):
            vrsettings.save_input_device("New microphone")

        self.assertEqual(self.local_path.read_text(encoding="utf-8"), original_text)

    def test_invalid_names_are_rejected_without_creating_file(self):
        for name in ("", "   ", None, 42):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    vrsettings.save_input_device(name)

        self.assertFalse(self.local_path.exists())


if __name__ == "__main__":
    unittest.main()
