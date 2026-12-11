"""Native Windows microphone chooser for VoiceRecord.

Design exception: Michel explicitly approved the small, normal Windows system
dialog for this recovery path. It uses TaskDialogIndirect unchanged; there is
no custom ReUI/web/Tk theme, layout, icon set, or additional dependency.

The ctypes declarations mirror ``commctrl.h``. Common Controls v6 is activated
only for the blocking dialog call via ``assets/native-dialog.manifest``.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from contextlib import contextmanager
from ctypes import wintypes


RETRY = object()

_ID_CANCEL = 2
_ID_APPLY = 1000
_ID_RETRY = 1001
_RADIO_ID_BASE = 2000

_WM_USER = 0x0400
_TDM_CLICK_BUTTON = _WM_USER + 102
_TDM_ENABLE_BUTTON = _WM_USER + 111

_TDN_CREATED = 0
_TDN_BUTTON_CLICKED = 2
_TDN_TIMER = 4
_TDN_DESTROYED = 5
_TDN_RADIO_BUTTON_CLICKED = 6

_TDF_ALLOW_DIALOG_CANCELLATION = 0x0008
_TDF_CALLBACK_TIMER = 0x0800
_TDF_NO_DEFAULT_RADIO_BUTTON = 0x4000
_TDF_SIZE_TO_CONTENT = 0x01000000

_S_OK = 0
_S_FALSE = 1
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_ULONG_PTR = ctypes.c_size_t
_LONG_PTR = ctypes.c_ssize_t
_CALLBACK_FACTORY = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)


class _TASKDIALOG_BUTTON(ctypes.Structure):
    _pack_ = 1  # CommCtrl.h wraps TaskDialog declarations in pshpack1.h.
    _fields_ = (
        ("nButtonID", ctypes.c_int),
        ("pszButtonText", wintypes.LPCWSTR),
    )


_PFTASKDIALOGCALLBACK = _CALLBACK_FACTORY(
    wintypes.LONG,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
    _LONG_PTR,
)


class _TASKDIALOGCONFIG(ctypes.Structure):
    _pack_ = 1  # CommCtrl.h wraps TaskDialog declarations in pshpack1.h.
    _fields_ = (
        ("cbSize", wintypes.UINT),
        ("hwndParent", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("dwFlags", wintypes.UINT),
        ("dwCommonButtons", wintypes.UINT),
        ("pszWindowTitle", wintypes.LPCWSTR),
        ("mainIcon", ctypes.c_void_p),
        ("pszMainInstruction", wintypes.LPCWSTR),
        ("pszContent", wintypes.LPCWSTR),
        ("cButtons", wintypes.UINT),
        ("pButtons", ctypes.POINTER(_TASKDIALOG_BUTTON)),
        ("nDefaultButton", ctypes.c_int),
        ("cRadioButtons", wintypes.UINT),
        ("pRadioButtons", ctypes.POINTER(_TASKDIALOG_BUTTON)),
        ("nDefaultRadioButton", ctypes.c_int),
        ("pszVerificationText", wintypes.LPCWSTR),
        ("pszExpandedInformation", wintypes.LPCWSTR),
        ("pszExpandedControlText", wintypes.LPCWSTR),
        ("pszCollapsedControlText", wintypes.LPCWSTR),
        ("footerIcon", ctypes.c_void_p),
        ("pszFooter", wintypes.LPCWSTR),
        ("pfCallback", _PFTASKDIALOGCALLBACK),
        ("lpCallbackData", _LONG_PTR),
        ("cxWidth", wintypes.UINT),
    )


class _ACTCTXW(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.ULONG),
        ("dwFlags", wintypes.DWORD),
        ("lpSource", wintypes.LPCWSTR),
        ("wProcessorArchitecture", wintypes.USHORT),
        ("wLangId", wintypes.WORD),
        ("lpAssemblyDirectory", wintypes.LPCWSTR),
        ("lpResourceName", wintypes.LPCWSTR),
        ("lpApplicationName", wintypes.LPCWSTR),
        ("hModule", wintypes.HMODULE),
    )


def _resource(*parts: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def _dialog_label(name: str) -> str:
    """Keep device names literal in a control that treats '&' as mnemonic."""
    return str(name).replace("\r", " ").replace("\n", " ").replace("&", "&&")


def _content(current: str, names: list[str], message: str | None) -> str:
    parts = []
    if message and message.strip():
        parts.append(message.strip())
    parts.append(f"Bisheriges Gerät: {current or '(nicht festgelegt)'}")
    if names:
        parts.append("Wähle eines der verfügbaren Mikrofone aus.")
    else:
        parts.append(
            "Kein eindeutig auswählbares Mikrofon gefunden. "
            "Gerät verbinden und erneut suchen."
        )
    parts.append("Der nächste F13-Druck startet die Aufnahme.")
    return "\n\n".join(parts)


def _send_message(hwnd, message: int, wparam: int, lparam: int = 0) -> int:
    user32 = ctypes.WinDLL("user32.dll", use_last_error=True)
    send = user32.SendMessageW
    send.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    send.restype = ctypes.c_ssize_t
    return int(send(hwnd, message, wparam, lparam))


def _callback_for(
    valid_radio_ids: set[int], cancel_event: threading.Event | None
) -> _PFTASKDIALOGCALLBACK:
    state = {"radio": 0, "destroyed": False}

    def callback(hwnd, notification, wparam, _lparam, _refdata):
        if notification == _TDN_CREATED:
            _send_message(hwnd, _TDM_ENABLE_BUTTON, _ID_APPLY, 0)
            if cancel_event is not None and cancel_event.is_set():
                _send_message(hwnd, _TDM_CLICK_BUTTON, _ID_CANCEL)
        elif notification == _TDN_RADIO_BUTTON_CLICKED:
            state["radio"] = int(wparam)
            enabled = int(state["radio"] in valid_radio_ids)
            _send_message(hwnd, _TDM_ENABLE_BUTTON, _ID_APPLY, enabled)
        elif notification == _TDN_BUTTON_CLICKED:
            if int(wparam) == _ID_APPLY and state["radio"] not in valid_radio_ids:
                return _S_FALSE
        elif notification == _TDN_TIMER:
            if cancel_event is not None and cancel_event.is_set():
                _send_message(hwnd, _TDM_CLICK_BUTTON, _ID_CANCEL)
        elif notification == _TDN_DESTROYED:
            state["destroyed"] = True
        return _S_OK

    return _PFTASKDIALOGCALLBACK(callback)


def choose_microphone(
    current: str,
    names: list[str],
    message: str | None = None,
    cancel_event: threading.Event | None = None,
) -> str | None | object:
    """Return an explicitly selected name, ``None`` for cancel, or ``RETRY``."""
    device_names = list(names)
    buttons = (_TASKDIALOG_BUTTON * 3)(
        _TASKDIALOG_BUTTON(_ID_APPLY, "Übernehmen"),
        _TASKDIALOG_BUTTON(_ID_RETRY, "Erneut suchen"),
        _TASKDIALOG_BUTTON(_ID_CANCEL, "Abbrechen"),
    )
    radios = (_TASKDIALOG_BUTTON * len(device_names))(
        *(
            _TASKDIALOG_BUTTON(_RADIO_ID_BASE + index, _dialog_label(name))
            for index, name in enumerate(device_names)
        )
    )
    radio_names = {
        _RADIO_ID_BASE + index: name for index, name in enumerate(device_names)
    }
    callback = _callback_for(set(radio_names), cancel_event)
    flags = (
        _TDF_ALLOW_DIALOG_CANCELLATION
        | _TDF_NO_DEFAULT_RADIO_BUTTON
        | _TDF_SIZE_TO_CONTENT
    )
    if cancel_event is not None:
        flags |= _TDF_CALLBACK_TIMER

    config = _TASKDIALOGCONFIG()
    config.cbSize = ctypes.sizeof(_TASKDIALOGCONFIG)
    config.dwFlags = flags
    config.pszWindowTitle = "VoiceRecord"
    config.pszMainInstruction = "Mikrofon nicht verfügbar"
    config.pszContent = _content(current, device_names, message)
    config.cButtons = len(buttons)
    config.pButtons = buttons
    config.nDefaultButton = _ID_RETRY
    config.cRadioButtons = len(radios)
    config.pRadioButtons = radios if radios else None
    config.nDefaultRadioButton = 0
    config.pfCallback = callback

    selected_button = ctypes.c_int(0)
    selected_radio = ctypes.c_int(0)
    try:
        result = _invoke_task_dialog(config, selected_button, selected_radio)
    except OSError:
        return None
    if result < 0:
        return None
    if selected_button.value == _ID_RETRY:
        return RETRY
    if selected_button.value != _ID_APPLY:
        return None
    return radio_names.get(selected_radio.value)


def _invoke_task_dialog(
    config: _TASKDIALOGCONFIG,
    selected_button: ctypes.c_int,
    selected_radio: ctypes.c_int,
) -> int:
    """Single native boundary, kept replaceable for tests without desktop UI."""
    with _common_controls_v6():
        comctl32 = ctypes.WinDLL("comctl32.dll", use_last_error=True)
        task_dialog = comctl32.TaskDialogIndirect
        task_dialog.argtypes = (
            ctypes.POINTER(_TASKDIALOGCONFIG),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(wintypes.BOOL),
        )
        task_dialog.restype = wintypes.LONG
        return int(
            task_dialog(
                ctypes.byref(config),
                ctypes.byref(selected_button),
                ctypes.byref(selected_radio),
                None,
            )
        )


@contextmanager
def _common_controls_v6():
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    create = kernel32.CreateActCtxW
    create.argtypes = (ctypes.POINTER(_ACTCTXW),)
    create.restype = wintypes.HANDLE
    activate = kernel32.ActivateActCtx
    activate.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ULONG_PTR))
    activate.restype = wintypes.BOOL
    deactivate = kernel32.DeactivateActCtx
    deactivate.argtypes = (wintypes.DWORD, _ULONG_PTR)
    deactivate.restype = wintypes.BOOL
    release = kernel32.ReleaseActCtx
    release.argtypes = (wintypes.HANDLE,)
    release.restype = None

    context = _ACTCTXW()
    context.cbSize = ctypes.sizeof(_ACTCTXW)
    context.lpSource = _resource("assets", "native-dialog.manifest")
    handle = create(ctypes.byref(context))
    if handle == _INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())

    cookie = _ULONG_PTR()
    if not activate(handle, ctypes.byref(cookie)):
        error = ctypes.get_last_error()
        release(handle)
        raise ctypes.WinError(error)
    try:
        yield
    finally:
        deactivate(0, cookie)
        release(handle)


__all__ = ["RETRY", "choose_microphone"]
