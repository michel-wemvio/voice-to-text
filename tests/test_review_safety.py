"""Safety regressions for review-window clipboard and target handling."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import review_window


class ReviewApiSafetyTests(unittest.TestCase):
    def test_insert_keeps_window_open_when_clipboard_write_fails(self):
        api = review_window.Api("urspruenglich")
        api.window = mock.Mock()

        with mock.patch.object(review_window.C, "set_clipboard", return_value=False):
            self.assertFalse(api.insert("bearbeiteter Text"))

        self.assertIsNone(api.action)
        api.window.destroy.assert_not_called()

    def test_copy_keeps_window_open_when_clipboard_write_fails(self):
        api = review_window.Api("urspruenglich")
        api.window = mock.Mock()

        with mock.patch.object(review_window.C, "set_clipboard", return_value=False):
            self.assertFalse(api.copy_only("bearbeiteter Text"))

        self.assertIsNone(api.action)
        api.window.destroy.assert_not_called()


class ReviewMainSafetyTests(unittest.TestCase):
    def _payload_path(self, directory: str) -> str:
        # Wie im Hauptprozess: vr_*.txt direkt im Temp-Ordner.
        fd, path = tempfile.mkstemp(prefix="vr_", suffix=".txt")
        with open(fd, "w", encoding="utf-8") as f:
            f.write("urspruenglich")
        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        return path

    def _webview_patches(self, action="insert"):
        state = {}
        window = mock.Mock()

        def create_window(*args, **kwargs):
            state["api"] = kwargs["js_api"]
            return window

        def start(**kwargs):
            getattr(state["api"], action)("bearbeiteter Text")

        return (
            mock.patch.object(
                review_window.webview,
                "create_window",
                side_effect=create_window,
            ),
            mock.patch.object(review_window.webview, "start", side_effect=start),
        )

    def test_failed_clipboard_write_never_pastes_stale_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._payload_path(directory)
            create, start = self._webview_patches()
            with create, start, \
                 mock.patch.object(
                     review_window.C, "set_clipboard", return_value=False
                 ), \
                 mock.patch.object(review_window.C, "paste") as paste:
                review_window.main(path, target=(11, 12))

        paste.assert_not_called()

    def test_insert_forwards_original_target_and_expected_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._payload_path(directory)
            create, start = self._webview_patches()
            with create, start, \
                 mock.patch.object(
                     review_window.C, "set_clipboard", return_value=True
                 ) as clipboard, \
                 mock.patch.object(
                     review_window.C, "paste", return_value=True
                 ) as paste, \
                 mock.patch.object(review_window.time, "sleep"):
                review_window.main(path, target=(11, 12))

        clipboard.assert_called_once_with("bearbeiteter Text")
        paste.assert_called_once_with(
            target=(11, 12), expected_text="bearbeiteter Text", force_focus=True
        )

    def test_missing_target_keeps_text_in_clipboard_without_paste(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._payload_path(directory)
            create, start = self._webview_patches()
            with create, start, \
                 mock.patch.object(
                     review_window.C, "set_clipboard", return_value=True
                 ), \
                 mock.patch.object(review_window.C, "paste") as paste:
                review_window.main(path, target=None)

        paste.assert_not_called()

    def test_cli_target_is_forwarded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._payload_path(directory)
            create, start = self._webview_patches()
            argv = ["review_window.py", path, "--target", "21", "22"]
            with create, start, \
                 mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(
                     review_window.C, "set_clipboard", return_value=True
                 ), \
                 mock.patch.object(
                     review_window.C, "paste", return_value=True
                 ) as paste, \
                 mock.patch.object(review_window.time, "sleep"):
                review_window.main()

        paste.assert_called_once_with(
            target=(21, 22), expected_text="bearbeiteter Text", force_focus=True
        )


class ReviewPayloadFileTests(unittest.TestCase):
    """--review <pfad> darf nur die eigene Temp-Datei lesen und loeschen."""

    def test_own_temp_file_is_read_and_removed(self):
        fd, path = tempfile.mkstemp(prefix="vr_", suffix=".txt")
        with open(fd, "w", encoding="utf-8") as f:
            f.write("Diktat")
        self.assertEqual(review_window._read_payload(path), "Diktat")
        self.assertFalse(Path(path).exists())

    def test_foreign_file_is_neither_read_nor_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            foreign = Path(directory) / "wichtig.txt"
            foreign.write_text("nicht anfassen", encoding="utf-8")
            self.assertEqual(review_window._read_payload(str(foreign)), "")
            self.assertTrue(foreign.exists(), "Fremde Datei darf nie geloescht werden")

    def test_vr_named_file_outside_temp_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "vr_abc.txt"
            fake.write_text("x", encoding="utf-8")
            review_window._read_payload(str(fake))
            self.assertTrue(fake.exists())

    def test_page_api_does_not_expose_the_window_object(self):
        api = review_window.Api("Text")
        public = [n for n in vars(api) if not n.startswith("_")]
        self.assertNotIn("window", public)


if __name__ == "__main__":
    unittest.main()
