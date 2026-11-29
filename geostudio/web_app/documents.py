"""Bounded independent MAP sessions for the classic multi-document editor."""
from __future__ import annotations

import os
import subprocess
import sys
import threading

from dataclasses import dataclass, field
from secrets import token_hex
from threading import RLock

from .data import PreviewWorkspace
from .tile_exports import TiledArchiveStore
from .native_picker import NativeMapPicker

MAX_DOCUMENTS = 10


@dataclass
class DocumentSession:
    workspace: PreviewWorkspace
    tile_exports: TiledArchiveStore
    native: NativeMapPicker
    native_lock: RLock = field(default_factory=RLock)


def make_session(workspace=None):
    workspace = workspace if workspace is not None else PreviewWorkspace()
    tiles = TiledArchiveStore(workspace)
    return DocumentSession(workspace, tiles, NativeMapPicker(workspace, tile_exports=tiles))


class DocumentRegistry:
    def __init__(self, initial=None):
        self._lock = RLock()
        self._sessions = {}
        self.initial_id = self.create(initial)

    def create(self, workspace=None):
        with self._lock:
            if len(self._sessions) >= MAX_DOCUMENTS:
                raise ValueError(f"Można otworzyć maksymalnie {MAX_DOCUMENTS} mapy naraz.")
            key = token_hex(16)
            self._sessions[key] = make_session(workspace)
            return key

    def get(self, key):
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                raise KeyError("Zakładka mapy została zamknięta.")
            return session

    def ids(self):
        with self._lock:
            return list(self._sessions)

    def close(self, key, *, discard=False):
        with self._lock:
            session = self.get(key)
            if session.workspace.editing_status().get("dirty") and not discard:
                raise ValueError("Mapa ma niezapisane zmiany.")
            del self._sessions[key]
            # Any in-flight request holds its own reference to this isolated
            # session; it can never modify a different tab.


class DocumentNativeBridge:
    """Only these existing, document-scoped operations reach the native picker."""
    _ALLOWED = frozenset({"open_map", "open_raster", "open_libraries", "save_recovery",
                          "restore_recovery", "save_map", "save_over_source",
                          "save_base_map", "save_baked_map", "save_tiled_export",
                          "save_generated_export"})

    def __init__(self, registry, access_gate=None, auto_check=True):
        self._registry = registry
        self._access_gate = access_gate
        self._auto_check = auto_check
        self._update_lock = threading.Lock()
        self._update_process = None

    def document_call(self, document_id, operation, args):
        if operation not in self._ALLOWED or not isinstance(args, list):
            raise ValueError("Nieprawidłowa operacja natywna.")
        session = self._registry.get(document_id)
        with session.native_lock:
            if self._access_gate is not None and not self._access_gate.allows_native(operation):
                raise PermissionError("Brak aktywnego dostępu. Zapisz otwarte mapy.")
            return getattr(session.native, operation)(*args)

    def change_account(self) -> dict:
        """Open a fresh login without killing this potentially dirty workspace."""
        if self._access_gate is None or not self._access_gate.status().get("loggedOut"):
            return {"started": False, "reason": "Najpierw wyloguj bieżące konto."}
        if getattr(sys, "frozen", False):
            args = [sys.executable, "--login"]
        else:
            args = [sys.executable, "-m", "geostudio.web_app", "--login"]
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
        try:
            subprocess.Popen(args, env=env)
        except OSError:
            return {"started": False, "reason": "Uruchom GeoStudio ponownie z opcją --login."}
        return {"started": True}

    # Sprawdzanie i instalacja aktualizacji nie zależą od konkretnej mapy,
    # więc muszą być dostępne także z paska zakładek (bez document_id).
    def _update_ready(self):
        from . import secure_update
        return (self._access_gate is not None
                and self._access_gate.status().get("active")
                and secure_update.installed_executable() is not None)

    def _maps_clean(self):
        try:
            return all(not self._registry.get(key).workspace.editing_status().get("dirty")
                       for key in self._registry.ids())
        except KeyError:
            return False

    def check_update(self, automatic=False) -> dict:
        from . import updater, secure_update
        current = updater.current_version()
        if automatic and not self._auto_check:
            return {"available": False, "current": current}
        if not self._update_ready():
            return {"available": False, "current": current,
                    "reason": "Aktualizacje wymagają aktywnego konta i zainstalowanej wersji z kluczem."}
        try:
            info = secure_update.check()
        except secure_update.UpdateError as error:
            return {"available": False, "current": current, "reason": str(error)}
        if not info:
            return {"available": False, "current": current}
        # Never pass the signed envelope or arbitrary URL to the webview.
        return {"available": True, "current": current, "version": info["version"]}

    def install_update(self, expected_version=None) -> dict:
        from . import secure_update
        if not self._update_lock.acquire(blocking=False):
            return {"started": False, "reason": "Aktualizacja jest już pobierana."}
        try:
            if self._update_process is not None and self._update_process.poll() is None:
                return {"started": False, "reason": "Aktualizacja oczekuje na zamknięcie GeoStudio."}
            if not self._update_ready():
                return {"started": False, "reason": "Aktualizacje nie są dostępne."}
            if not self._maps_clean():
                return {"started": False, "reason": "Zapisz wszystkie otwarte mapy przed aktualizacją."}
            info = secure_update.check()
            if not info or info["version"] != expected_version:
                return {"started": False, "reason": "Wersja zmieniła się. Sprawdź aktualizacje ponownie."}
            exe = secure_update.installed_executable()
            if exe is None:
                return {"started": False, "reason": "Nie znaleziono instalacji GeoStudio."}
            self._update_process = secure_update.schedule(
                info, exe, lambda: self._maps_clean() and self._update_ready())
            return {"started": True, "reason": "Pobrano i zweryfikowano instalator. Zapisz pracę i zamknij wszystkie okna GeoStudio w ciągu 10 minut. Aktualizacja uruchomi się automatycznie."}
        except secure_update.UpdateError as error:
            return {"started": False, "reason": str(error)}
        except (OSError, KeyError, ValueError):
            return {"started": False, "reason": "Nie udało się przygotować aktualizacji."}
        finally:
            self._update_lock.release()


class ScopedAttribute:
    """Resolve the session per HTTP request, including Starlette threadpool calls."""
    def __init__(self, context, attribute):
        self._context = context
        self._attribute = attribute

    def __getattr__(self, name):
        return getattr(getattr(self._context.get(), self._attribute), name)
