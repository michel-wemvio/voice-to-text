"""ABI and behavior tests for the native microphone TaskDialog.

The real desktop API is replaced at the single system boundary. These tests
never create a window.
"""

from __future__ import annotations

import ctypes
import threading
import unittest
from unittest import mock

import microphone_dialog as dialog


class MicrophoneDialogTests(unittest.TestCase):
    def test_returns_only_the_explicitly_selected_microphone(self):
        captured = {}

        def select_second(config, button, radio):
            captured["config"] = config
            captured["buttons"] = [
                config.pButtons[i].pszButtonText for i in range(config.cButtons)
            ]
            captured["radios"] = [
                config.pRadioButtons[i].pszButtonText
                for i in range(config.cRadioButtons)
            ]
            button.value = dialog._ID_APPLY
            radio.value = dialog._RADIO_ID_BASE + 1
            return 0

        with mock.patch.object(
            dialog, "_invoke_task_dialog", side_effect=select_second
        ):
            result = dialog.choose_microphone(
                "Altes Mikrofon",
                ["Mikrofon A", "Mikrofon B"],
                message="Das gespeicherte Gerät fehlt.",
            )

        config = captured["config"]
        self.assertEqual(result, "Mikrofon B")
        self.assertEqual(config.pszWindowTitle, "VoiceRecord")
        self.assertEqual(config.pszMainInstruction, "Mikrofon nicht verfügbar")
        self.assertIn("Bisheriges Gerät: Altes Mikrofon", config.pszContent)
        self.assertIn("nächste F13-Druck startet die Aufnahme", config.pszContent)
        self.assertEqual(captured["buttons"], ["Übernehmen", "Erneut suchen", "Abbrechen"])
        self.assertEqual(captured["radios"], ["Mikrofon A", "Mikrofon B"])
        self.assertTrue(config.dwFlags & dialog._TDF_NO_DEFAULT_RADIO_BUTTON)
        self.assertEqual(config.nDefaultRadioButton, 0)

    def test_retry_returns_singleton_without_selecting_a_name(self):
        def retry(_config, button, radio):
            button.value = dialog._ID_RETRY
            radio.value = dialog._RADIO_ID_BASE
            return 0

        with mock.patch.object(dialog, "_invoke_task_dialog", side_effect=retry):
            result = dialog.choose_microphone("Alt", ["Mikrofon A"])

        self.assertIs(result, dialog.RETRY)

    def test_apply_without_radio_selection_returns_none(self):
        def apply_without_radio(_config, button, radio):
            button.value = dialog._ID_APPLY
            radio.value = 0
            return 0

        with mock.patch.object(
            dialog, "_invoke_task_dialog", side_effect=apply_without_radio
        ):
            result = dialog.choose_microphone("Alt", ["Mikrofon A"])

        self.assertIsNone(result)

    def test_empty_names_show_actionable_text_and_no_radio_pointer(self):
        captured = {}

        def cancel(config, button, _radio):
            captured["config"] = config
            button.value = dialog._ID_CANCEL
            return 0

        with mock.patch.object(dialog, "_invoke_task_dialog", side_effect=cancel):
            result = dialog.choose_microphone("RODECaster", [])

        config = captured["config"]
        self.assertIsNone(result)
        self.assertEqual(config.cRadioButtons, 0)
        self.assertFalse(bool(config.pRadioButtons))
        self.assertIn(
            "Kein eindeutig auswählbares Mikrofon gefunden. "
            "Gerät verbinden und erneut suchen.",
            config.pszContent,
        )

    def test_callback_disables_apply_until_a_radio_is_chosen(self):
        callback = dialog._callback_for({dialog._RADIO_ID_BASE}, None)
        with mock.patch.object(dialog, "_send_message") as send:
            callback(123, dialog._TDN_CREATED, 0, 0, 0)
            blocked = callback(
                123, dialog._TDN_BUTTON_CLICKED, dialog._ID_APPLY, 0, 0
            )
            callback(
                123,
                dialog._TDN_RADIO_BUTTON_CLICKED,
                dialog._RADIO_ID_BASE,
                0,
                0,
            )
            accepted = callback(
                123, dialog._TDN_BUTTON_CLICKED, dialog._ID_APPLY, 0, 0
            )

        self.assertEqual(blocked, dialog._S_FALSE)
        self.assertEqual(accepted, dialog._S_OK)
        self.assertEqual(
            send.call_args_list,
            [
                mock.call(123, dialog._TDM_ENABLE_BUTTON, dialog._ID_APPLY, 0),
                mock.call(123, dialog._TDM_ENABLE_BUTTON, dialog._ID_APPLY, 1),
            ],
        )

    def test_cancel_event_closes_dialog_from_timer_callback(self):
        cancel_event = threading.Event()
        callback = dialog._callback_for(set(), cancel_event)
        cancel_event.set()

        with mock.patch.object(dialog, "_send_message") as send:
            callback(456, dialog._TDN_TIMER, 200, 0, 0)

        send.assert_called_once_with(
            456, dialog._TDM_CLICK_BUTTON, dialog._ID_CANCEL
        )

    def test_cancel_event_enables_native_callback_timer(self):
        captured = {}

        def cancel(config, button, _radio):
            captured["flags"] = config.dwFlags
            button.value = dialog._ID_CANCEL
            return 0

        with mock.patch.object(dialog, "_invoke_task_dialog", side_effect=cancel):
            result = dialog.choose_microphone(
                "Alt", ["Mikrofon A"], cancel_event=threading.Event()
            )

        self.assertIsNone(result)
        self.assertTrue(captured["flags"] & dialog._TDF_CALLBACK_TIMER)

    def test_system_failure_is_fail_safe_cancel(self):
        with mock.patch.object(
            dialog, "_invoke_task_dialog", side_effect=OSError("unavailable")
        ):
            self.assertIsNone(dialog.choose_microphone("Alt", ["Mikrofon A"]))

        with mock.patch.object(dialog, "_invoke_task_dialog", return_value=-1):
            self.assertIsNone(dialog.choose_microphone("Alt", ["Mikrofon A"]))

    def test_common_controls_activation_context_loads_without_showing_ui(self):
        with dialog._common_controls_v6():
            comctl32 = ctypes.WinDLL("comctl32.dll", use_last_error=True)
            self.assertTrue(comctl32.TaskDialogIndirect)

    def test_native_struct_layout_matches_commctrl_abi(self):
        pointer_size = ctypes.sizeof(ctypes.c_void_p)
        self.assertEqual(
            ctypes.sizeof(dialog._TASKDIALOG_BUTTON),
            12 if pointer_size == 8 else 8,
        )
        self.assertEqual(
            ctypes.sizeof(dialog._TASKDIALOGCONFIG),
            160 if pointer_size == 8 else 96,
        )
        self.assertEqual(
            dialog._TASKDIALOG_BUTTON.pszButtonText.offset,
            4,
        )

    def test_send_message_uses_pointer_sized_lresult(self):
        class FakeFunction:
            argtypes = None
            restype = None

            def __call__(self, *_args):
                return 17

        fake_function = FakeFunction()
        fake_dll = mock.Mock(SendMessageW=fake_function)
        with mock.patch.object(dialog.ctypes, "WinDLL", return_value=fake_dll):
            result = dialog._send_message(1, 2, 3, 4)

        self.assertEqual(result, 17)
        self.assertIs(fake_function.restype, ctypes.c_ssize_t)


if __name__ == "__main__":
    unittest.main()
