"""Opt-in: exercise only this process's native dialogs; no settings/audio/paste.

Screenshots contain only the test dialog and stay in ignored .venv.
"""
import os
import ctypes
from pathlib import Path
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import win32gui
import win32process
import win32ui
from PIL import Image
import microphone_dialog as dialog
import record_test as engine


def capture_own_window(hwnd, path):
    """Render only the verified test window; never capture another app behind it."""
    assert win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid()
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    window_dc = win32gui.GetWindowDC(hwnd)
    source_dc = win32ui.CreateDCFromHandle(window_dc)
    memory_dc = source_dc.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(source_dc, width, height)
    memory_dc.SelectObject(bitmap)
    try:
        if not ctypes.windll.user32.PrintWindow(hwnd, memory_dc.GetSafeHdc(), 2):
            raise RuntimeError('Windows did not render the test dialog')
        pixels = bitmap.GetBitmapBits(True)
        Image.frombuffer('RGB', (width, height), pixels, 'raw', 'BGRX', 0, 1).save(path)
    finally:
        memory_dc.DeleteDC()
        source_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, window_dc)
        win32gui.DeleteObject(bitmap.GetHandle())


def run_case(label, names, action):
    cancel = threading.Event()
    seen = threading.Event()
    errors = []

    def drive_own_dialog():
        try:
            deadline = time.monotonic() + 5
            matches = []
            def inspect(hwnd, _):
                if (win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid()
                        and win32gui.GetClassName(hwnd) == "#32770"
                        and win32gui.IsWindowVisible(hwnd)):
                    matches.append(hwnd)
            while time.monotonic() < deadline and not matches:
                win32gui.EnumWindows(inspect, None)
                time.sleep(.05)
            assert len(matches) == 1, "Exactly one own native test dialog expected"
            hwnd = matches[0]
            time.sleep(.25)
            capture_own_window(hwnd, Path('.venv') / f'microphone-dialog-{label}.png')
            seen.set()
            if action == "apply":
                win32gui.SendMessage(hwnd, 0x400 + 110, 2000, 0)
                win32gui.SendMessage(hwnd, 0x400 + 102, 1000, 0)
            elif action == "retry":
                win32gui.SendMessage(hwnd, 0x400 + 102, 1001, 0)
            else:
                cancel.set()
        except Exception as exc:
            errors.append(exc)
            cancel.set()

    watchdog = threading.Timer(8, cancel.set)
    driver = threading.Thread(target=drive_own_dialog, daemon=True)
    watchdog.start()
    driver.start()
    try:
        result = dialog.choose_microphone('Test-Mikrofon nicht angeschlossen', names,
                                           cancel_event=cancel)
    finally:
        watchdog.cancel()
    driver.join(6)
    assert seen.is_set() and not errors, f"Native dialog failed: {errors}"
    expected = names[0] if action == "apply" else dialog.RETRY if action == "retry" else None
    assert result == expected, f"Unexpected dialog result for {label}"
    print(f"PASS native dialog: {label}")


if __name__ == '__main__':
    ctypes.windll.user32.SetProcessDPIAware()
    run_case('selection', ['Mikrofon A', 'Mikrofon B'], 'apply')
    run_case('empty', [], 'retry')
    run_case('cancel', ['Mikrofon A'], 'cancel')
    run_case('windows-devices', engine.available_input_devices(), 'cancel')
