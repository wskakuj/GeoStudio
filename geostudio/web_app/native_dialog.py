"""Isolate Tcl/Tk desktop dialogs from the editor and its worker threads.

The helper runs one dialog on its own main thread. It never authenticates,
opens a map, serves HTTP, or reads/writes the selected files. Only the parent
native bridge may use the result. A Tcl fatal error terminates the helper,
not the user's editor or unsaved maps.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

_LOCK = threading.Lock()
# The existing JS bridge gives up after 120 seconds. Finish or fail first.
DIALOG_TIMEOUT = 105
MAX_MESSAGE = 128 * 1024
_PREFIX = "geostudio-dialog-"
_ALLOWED = {
    "open": {"title", "initialdir", "filetypes"},
    "multiple": {"title", "initialdir", "filetypes"},
    "directory": {"title", "initialdir"},
    "save": {"title", "initialdir", "initialfile", "filetypes",
             "defaultextension", "confirmoverwrite"},
    "yes_no": {"title", "message"},
    "probe": set(),
}


def _validate(operation, options):
    if not isinstance(operation, str) or operation not in _ALLOWED:
        raise ValueError("Unknown native dialog.")
    if not isinstance(options, dict) or set(options) - _ALLOWED[operation]:
        raise ValueError("Unknown native dialog option.")
    for key, value in options.items():
        if key == "confirmoverwrite":
            if type(value) is not bool:
                raise ValueError("Invalid dialog option.")
        elif key == "filetypes":
            if (not isinstance(value, (tuple, list)) or not 1 <= len(value) <= 16
                    or any(not isinstance(item, (tuple, list)) or len(item) != 2
                           or any(not isinstance(v, str) or len(v) > 1024 or "\x00" in v
                                  for v in item) for item in value)):
                raise ValueError("Invalid file filters.")
        elif not isinstance(value, str) or len(value) > 32768 or "\x00" in value:
            raise ValueError("Invalid dialog option.")


def _valid_result(operation, value):
    if operation in ("probe", "yes_no"):
        return type(value) is bool
    if operation == "multiple":
        return isinstance(value, list) and all(isinstance(v, str) and "\x00" not in v
                                               for v in value)
    return isinstance(value, str) and "\x00" not in value


def _read_message(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_MESSAGE + 1)
    if len(raw) > MAX_MESSAGE:
        raise ValueError("Dialog message too large.")
    return json.loads(raw)


def _write_message(path, value):
    raw = json.dumps(value, ensure_ascii=True).encode("ascii")
    if len(raw) > MAX_MESSAGE:
        raise ValueError("Dialog message too large.")
    with path.open("xb") as stream:
        stream.write(raw)


def _helper_command(request):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--native-dialog", str(request)]
    return [sys.executable, "-m", "geostudio.web_app", "--native-dialog", str(request)]


def run_dialog(operation, **options):
    """Call from any editor worker; no Tcl objects ever enter that worker."""
    _validate(operation, options)
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("Inne okno wyboru pliku jest już otwarte.")
    try:
        with tempfile.TemporaryDirectory(prefix=_PREFIX) as directory:
            request = Path(directory) / "request.json"
            response = request.with_name("response.json")
            _write_message(request, {"operation": operation, "options": options})
            # Independent PyInstaller process, not a worker of the previous
            # bootloader instance. No shell, no remote data, no credentials.
            env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
            try:
                completed = subprocess.run(
                    _helper_command(request), env=env,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=DIALOG_TIMEOUT, check=False,
                )
                if completed.returncode != 0:
                    raise RuntimeError(
                        "Okno wyboru pliku zakończyło się błędem "
                        f"(kod {completed.returncode}). Edytor pozostaje otwarty."
                    )
                result = _read_message(response)
                if (not isinstance(result, dict) or set(result) != {"value"}
                        or not _valid_result(operation, result["value"])):
                    raise ValueError("Invalid dialog response.")
                return result["value"]
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    "Przekroczono czas oczekiwania na okno wyboru pliku. Spróbuj ponownie."
                ) from exc
            except (OSError, ValueError, TypeError) as exc:
                raise RuntimeError(
                    "Nie udało się odebrać odpowiedzi z okna wyboru pliku."
                ) from exc
    finally:
        _LOCK.release()


def _show_dialog(operation, options):
    # This function is ONLY called by the helper's main thread. Import Tk
    # here, not in the parent bridge; no interpreter crosses a thread boundary.
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Tk dialog requires the process main thread.")
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        root.update()
        if operation == "probe":
            # Exercise the actual bundled Tcl/Tk runtime without requiring a
            # person to click a dialog, and without opening the real editor.
            return bool(root.winfo_exists())
        if operation == "yes_no":
            return bool(messagebox.askyesno(parent=root, **options))
        if operation == "multiple":
            result = filedialog.askopenfilenames(parent=root, **options)
            if isinstance(result, str):
                return list(root.tk.splitlist(result)) if result else []
            return list(result or ())
        if operation == "directory":
            return filedialog.askdirectory(parent=root, mustexist=True, **options) or ""
        if operation == "open":
            return filedialog.askopenfilename(parent=root, **options) or ""
        if operation == "save":
            return filedialog.asksaveasfilename(parent=root, **options) or ""
        raise ValueError("Unknown dialog.")
    finally:
        root.destroy()


def handle_request(request):
    """Hidden command-line entry: dialog only, never editor or authorization."""
    try:
        path = Path(request).resolve(strict=True)
        if path.name != "request.json" or not path.parent.name.startswith(_PREFIX):
            return 1
        data = _read_message(path)
        if not isinstance(data, dict) or set(data) != {"operation", "options"}:
            return 1
        operation, options = data["operation"], data["options"]
        _validate(operation, options)
        result = _show_dialog(operation, options)
        if not _valid_result(operation, result):
            return 1
        _write_message(path.with_name("response.json"), {"value": result})
        return 0
    except Exception:
        return 1
