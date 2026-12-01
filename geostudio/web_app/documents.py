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
    recovery_lock: RLock = field(default_factory=RLock)
    recovery_timer: threading.Timer | None = None
    recovery_pending: bool = False
    recovery_stopped: bool = False
    recovery_error: str = ""

    def queue_recovery(self):
        # A fixed short coalescing interval, not a trailing debounce:
        # continuous drawing must still produce periodic checkpoints.
        with self.recovery_lock:
            if self.recovery_stopped:
                return
            self.recovery_pending = True
            if self.recovery_timer is None:
                timer = threading.Timer(1.0, self._write_recovery)
                timer.daemon = True
                self.recovery_timer = timer
                timer.start()

    def _write_recovery(self):
        with self.recovery_lock:
            if self.recovery_stopped:
                return
            self.recovery_pending = False
        try:
            with self.native_lock:
                if not self.recovery_stopped:
                    self.native.save_recovery()
                    self.recovery_error = ""
        except Exception as exc:
            self.recovery_error = str(exc)
        finally:
            with self.recovery_lock:
                self.recovery_timer = None
                if self.recovery_pending and not self.recovery_stopped:
                    self.queue_recovery()

    def flush_recovery(self):
        # Stop queued writes before the final synchronous checkpoint.
        with self.recovery_lock:
            self.recovery_stopped = True
            self.recovery_pending = False
            if self.recovery_timer is not None:
                self.recovery_timer.cancel()
                self.recovery_timer = None
        with self.native_lock:
            return self.native._flush_recovery()

    def resume_recovery(self):
        with self.recovery_lock:
            self.recovery_stopped = False
        self.queue_recovery()


def make_session(workspace=None):
    workspace = workspace if workspace is not None else PreviewWorkspace()
    tiles = TiledArchiveStore(workspace)
    return DocumentSession(workspace, tiles, NativeMapPicker(workspace, tile_exports=tiles))


class DocumentRegistry:
    def __init__(self, initial=None, *, recovery_enabled=False):
        self._lock = RLock()
        self.recovery_enabled = recovery_enabled
        self._close_frozen = False
        self._sessions = {}
        self._operations = 0
        self._update_frozen = False
        self.initial_id = self.create(initial)

    def create(self, workspace=None):
        with self._lock:
            if self._update_frozen or self._close_frozen:
                raise ValueError("Trwa aktualizacja lub zamykanie GeoStudio.")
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
            if self._update_frozen or self._close_frozen:
                raise ValueError("Trwa aktualizacja lub zamykanie GeoStudio.")
            session = self.get(key)
            if session.workspace.editing_status().get("dirty") and not discard:
                raise ValueError("Mapa ma niezapisane zmiany.")
            if self.recovery_enabled:
                # The DELETE itself is tracked. Never race an unfinished edit
                # or a native Save As dialog and then discard its workspace.
                if self._operations > 1:
                    raise ValueError("Poczekaj na zakończenie operacji przed zamknięciem.")
                try:
                    session.flush_recovery()
                except Exception as exc:
                    session.resume_recovery()
                    raise ValueError("Nie można zamknąć mapy: nie zapisano kopii awaryjnej. "+str(exc)) from exc
            del self._sessions[key]
            # Any in-flight request holds its own reference to this isolated
            # session; it can never modify a different tab.


    def begin_operation(self):
        """Track all native and mutating HTTP operations across every tab."""
        with self._lock:
            if self._update_frozen or self._close_frozen:
                return False
            self._operations += 1
            return True

    def end_operation(self):
        with self._lock:
            self._operations -= 1

    def freeze_for_update(self):
        # No new mutation may enter between the last dirty check and shutdown.
        # Fail fast instead of waiting for a long-running save or import.
        with self._lock:
            if self._update_frozen or self._close_frozen or self._operations:
                return False
            if any(s.workspace.editing_status().get("dirty") for s in self._sessions.values()):
                return False
            self._update_frozen = True
            return True

    def unfreeze_update(self):
        with self._lock:
            self._update_frozen = False

    def flush_for_close(self):
        """Freeze committed revisions, then checkpoint EVERY open tab."""
        if not self.recovery_enabled:
            return
        with self._lock:
            if self._close_frozen:
                return
            if self._operations or self._update_frozen:
                raise ValueError("Poczekaj na zakończenie edycji lub zapisu i zamknij ponownie.")
            self._close_frozen = True
            sessions = list(self._sessions.values())
        try:
            for session in sessions:
                session.flush_recovery()
        except Exception:
            with self._lock:
                self._close_frozen = False
            for session in sessions:
                session.resume_recovery()
            raise


class DocumentNativeBridge:
    """Only these existing, document-scoped operations reach the native picker."""
    _ALLOWED = frozenset({"open_map", "open_raster", "open_libraries", "save_recovery",
                          "restore_recovery", "restore_saved_session", "save_map", "save_over_source",
                          "save_base_map", "save_baked_map", "save_tiled_export",
                          "save_generated_export", "generate_val_folder"})

    def __init__(self, registry, access_gate=None, auto_check=True, close_window=None, close_notice=None):
        self._registry = registry
        self._access_gate = access_gate
        self._auto_check = auto_check
        self._auto_checked = False
        self._close_window = close_window
        self._close_notice = close_notice
        self._update_lock = threading.Lock()
        self._progress_lock = threading.Lock()
        self._cancel_download = threading.Event()
        self._progress = {"phase": "idle", "received": 0, "total": 0}
        self._prepared_update = None

    def document_call(self, document_id, operation, args):
        if operation not in self._ALLOWED or not isinstance(args, list):
            raise ValueError("Nieprawidłowa operacja natywna.")
        if not self._registry.begin_operation():
            raise RuntimeError("Trwa aktualizacja GeoStudio.")
        try:
            session = self._registry.get(document_id)
            with session.native_lock:
                if self._access_gate is not None and not self._access_gate.allows_native(operation):
                    raise PermissionError("Brak aktywnego dostępu. Zapisz otwarte mapy.")
                # New startup recovery is available only through the scoped,
                # entitlement-checked document bridge, not the legacy picker.
                if operation == "restore_saved_session":
                    return session.native._restore_saved_session(*args)
                return getattr(session.native, operation)(*args)
        finally:
            self._registry.end_operation()

    def list_recoveries(self, automatic=False):
        if type(automatic) is not bool:
            raise ValueError("Nieprawidłowy tryb listy kopii awaryjnych.")
        if not self._registry.recovery_enabled:
            return []
        if self._access_gate is not None and not self._access_gate.allows_native("restore_saved_session"):
            raise PermissionError("Odzyskiwanie wymaga aktywnego dostępu.")
        from .native_picker import preference_file
        from .recovery import LocalRecoveryStore
        # Do not offer the journal of a recovered or actively edited tab again.
        active=set()
        for key in self._registry.ids():
            try:
                session=self._registry.get(key)
            except KeyError:
                continue
            if session.workspace.editing_status().get("dirty") and session.native._recovery_generation:
                active.add(session.native._recovery_key)
        return [r for r in LocalRecoveryStore(preference_file().parent/"recovery").entries(
                    include_skipped=not automatic) if r["key"] not in active]

    def skip_recoveries(self, entries):
        """Persist a dismissal locally without deleting or restoring any MAP."""
        if not self._registry.recovery_enabled:
            raise ValueError("Kopie awaryjne są niedostępne.")
        if self._access_gate is not None and not self._access_gate.allows_native("restore_saved_session"):
            raise PermissionError("Odzyskiwanie wymaga aktywnego dostępu.")
        from .native_picker import preference_file
        from .recovery import LocalRecoveryStore
        return LocalRecoveryStore(preference_file().parent/"recovery").skip_entries(entries)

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
        if automatic:
            with self._progress_lock:
                if not self._auto_check or self._auto_checked:
                    return {"available": False, "current": current}
                self._auto_checked = True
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
        return {"available": True, "current": current, "version": info["version"],
                "size": info.get("size", 0)}

    def update_progress(self) -> dict:
        """Read only local byte counts; never poll GitHub from the progress UI."""
        with self._progress_lock:
            return dict(self._progress)

    def _report_progress(self, phase, received, total):
        from .secure_update import UpdateError
        with self._progress_lock:
            if self._cancel_download.is_set():
                raise UpdateError("Anulowano pobieranie aktualizacji.")
            self._progress = {"phase": phase, "received": received, "total": total}

    def cancel_update(self) -> dict:
        from .secure_update import discard_prepared
        with self._progress_lock:
            phase = self._progress["phase"]
            if phase in ("checking", "downloading", "verifying"):
                self._cancel_download.set()
                return {"cancelled": True}
            if phase != "ready":
                return {"cancelled": False}
            prepared, self._prepared_update = self._prepared_update, None
            self._progress = {"phase": "idle", "received": 0, "total": 0}
        discard_prepared(prepared)
        self._registry.unfreeze_update()
        return {"cancelled": True}

    def _allow_window_close(self):
        # Native X / Alt+F4 cannot interrupt the protected staging operation.
        # Closing is allowed once the user cancels or verified staging succeeds.
        with self._progress_lock:
            phase = self._progress["phase"]
        if phase in ("checking", "downloading", "verifying", "ready", "finalizing"):
            return False
        if phase == "closing" or not self._registry.recovery_enabled:
            return True
        try:
            self._registry.flush_for_close()
            return True
        except Exception as exc:
            if self._close_notice is not None:
                self._close_notice("Nie zamknięto GeoStudio, aby chronić zmiany. "+str(exc))
            return False

    def install_update(self, expected_version=None) -> dict:
        from . import secure_update
        if not self._update_lock.acquire(blocking=False):
            return {"started": False, "reason": "Aktualizacja jest już pobierana."}
        frozen = False
        prepared = None
        keep = False
        try:
            with self._progress_lock:
                if self._prepared_update is not None or self._progress["phase"] in ("finalizing", "closing"):
                    return {"started": False, "reason": "Aktualizacja jest już przygotowana."}
                self._cancel_download.clear()
                self._progress = {"phase": "checking", "received": 0, "total": 0}
            if not self._update_ready() or self._close_window is None:
                raise secure_update.UpdateError("Aktualizacje nie są dostępne.")
            if not self._maps_clean() or not self._registry.freeze_for_update():
                raise secure_update.UpdateError("Zapisz wszystkie mapy i poczekaj na zakończenie operacji.")
            frozen = True
            info = secure_update.check()
            if not info or info["version"] != expected_version:
                raise secure_update.UpdateError("Wersja zmieniła się. Sprawdź aktualizacje ponownie.")
            self._report_progress("checking", 0, info["size"])
            exe = secure_update.installed_executable()
            if exe is None:
                raise secure_update.UpdateError("Nie znaleziono instalacji GeoStudio.")
            prepared = secure_update.prepare_update(
                info, exe, lambda: self._maps_clean() and self._update_ready(),
                progress=self._report_progress)
            with self._progress_lock:
                if self._cancel_download.is_set():
                    raise secure_update.UpdateError("Anulowano pobieranie aktualizacji.")
                self._prepared_update = prepared
                self._progress = {"phase": "ready", "received": prepared.size, "total": prepared.size}
                keep = True
            return {"started": True, "version": prepared.version}
        except secure_update.UpdateError as error:
            return {"started": False, "reason": str(error)}
        except Exception:
            return {"started": False, "reason": "Nie udało się przygotować aktualizacji."}
        finally:
            if not keep:
                secure_update.discard_prepared(prepared)
                if frozen:
                    self._registry.unfreeze_update()
                with self._progress_lock:
                    if self._prepared_update is None and self._progress["phase"] not in ("finalizing", "closing"):
                        self._progress = {"phase": "idle", "received": 0, "total": 0}
            self._update_lock.release()

    def finish_update(self, expected_version=None) -> dict:
        """Request a normal GUI close only for the already verified update."""
        from . import secure_update
        with self._progress_lock:
            prepared = self._prepared_update
            if (prepared is None or self._progress["phase"] != "ready"
                    or prepared.version != expected_version):
                return {"closing": False, "reason": "Brak przygotowanej aktualizacji."}
            self._progress["phase"] = "finalizing"
        try:
            if not self._maps_clean() or not self._update_ready():
                raise secure_update.UpdateError("Zapisz mapy i sprawdź dostęp przed aktualizacją.")
            with self._progress_lock:
                self._progress["phase"] = "closing"
            if self._close_window():
                return {"closing": True}
            raise secure_update.UpdateError("Nie udało się zamknąć okna GeoStudio.")
        except Exception as error:
            with self._progress_lock:
                # The main thread might already have consumed the prepared
                # update after the native event loop returned.
                if self._prepared_update is None:
                    return {"closing": True}
                self._prepared_update = None
                self._progress = {"phase": "idle", "received": 0, "total": 0}
            secure_update.discard_prepared(prepared)
            self._registry.unfreeze_update()
            return {"closing": False, "reason": str(error) if isinstance(error, secure_update.UpdateError)
                    else "Nie udało się zamknąć okna GeoStudio. Spróbuj ponownie."}

    def _take_prepared_update(self):
        """Only main(), after a normal webview.start() return, calls this."""
        with self._progress_lock:
            if self._progress["phase"] != "closing":
                return None
            prepared, self._prepared_update = self._prepared_update, None
            return prepared

    def _discard_pending_update(self):
        from . import secure_update
        with self._progress_lock:
            prepared, self._prepared_update = self._prepared_update, None
            self._cancel_download.set()
        secure_update.discard_prepared(prepared)


class ScopedAttribute:
    """Resolve the session per HTTP request, including Starlette threadpool calls."""
    def __init__(self, context, attribute):
        self._context = context
        self._attribute = attribute

    def __getattr__(self, name):
        return getattr(getattr(self._context.get(), self._attribute), name)
