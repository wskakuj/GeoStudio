from types import SimpleNamespace
import sys

from geostudio.web_app import __main__ as desktop


def test_native_runtime_check_is_windows_only(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "clr", SimpleNamespace(AddReference=calls.append))
    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="posix"))
    desktop._check_windows_runtime()
    assert calls == []
    monkeypatch.setattr(desktop, "os", SimpleNamespace(name="nt"))
    desktop._check_windows_runtime()
    assert calls == ["System.Windows.Forms"]


def test_loader_error_detection_is_specific():
    assert desktop._is_pythonnet_loader_error(RuntimeError(
        "Failed to resolve Python.Runtime.Loader.Initialize from Python.Runtime.dll"))
    assert not desktop._is_pythonnet_loader_error(RuntimeError("Other runtime failure"))

def test_explorer_positional_map_path_and_existing_flag(tmp_path):
    import pytest
    path = tmp_path / "Porządzie — mapa robocza.MAP"
    assert desktop._parse_arguments([str(path)]).map == path
    assert desktop._parse_arguments(["--map", str(path)]).map == path
    assert desktop._parse_arguments([]).map is None
    with pytest.raises(SystemExit):
        desktop._parse_arguments(["--map", str(path), str(path)])


def test_startup_map_uses_native_source_and_requires_access(monkeypatch, tmp_path):
    import pytest
    from conftest import MapBuilder
    from geostudio.web_app import native_picker, documents
    settings = tmp_path / "settings" / "preferences.json"
    monkeypatch.setattr(native_picker, "preference_file", lambda: settings)
    path = tmp_path / "Porządzie — mapa robocza.MAP"
    raw = MapBuilder().object("5310", "A", {"A1": "1"}).build()
    path.write_bytes(raw)
    registry = documents.DocumentRegistry(recovery_enabled=True)
    app = SimpleNamespace(state=SimpleNamespace(documents=registry))
    session = registry.get(registry.initial_id)
    gate = SimpleNamespace(allows_native=lambda operation: False)
    with pytest.raises(PermissionError):
        desktop._load_startup_map(app, path, gate)
    assert session.native._source_path is None
    gate.allows_native = lambda operation: operation == "open_map"
    meta = desktop._load_startup_map(app, path, gate)["metadata"]
    assert meta["objectCount"] == 1
    assert session.native._source_path == path.resolve()
    assert session.native._recovery_source_key
    assert native_picker.read_last_map_directory(settings) == str(tmp_path)
    assert path.read_bytes() == raw
    bridge = documents.DocumentNativeBridge(registry)
    with pytest.raises(ValueError):
        bridge.document_call(registry.initial_id, "_open_map_path", [str(path)])


def test_startup_map_not_read_if_login_cancelled(monkeypatch, tmp_path):
    from geostudio.web_app import firebase_login
    monkeypatch.setattr(firebase_login, "run_login", lambda **kwargs: None)
    # This file does not exist: cancellation must never attempt to open it.
    assert desktop.main([str(tmp_path / "missing.MAP")]) == 0
