"""The isolated desktop helper must never open the editor or mutate a MAP."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

import pytest

from conftest import MapBuilder
from geostudio.web_app import native_dialog as dialog
from geostudio.web_app import native_picker as picker
from geostudio.web_app.data import PreviewWorkspace


def test_native_dialog_protocol_from_worker(monkeypatch, tmp_path):
    selected = str(tmp_path / "Józefowo mapa.MAP")
    requests = []

    def fake_run(command, **kwargs):
        path = Path(command[-1])
        request = json.loads(path.read_bytes())
        requests.append(request)
        assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
        assert kwargs["timeout"] < 120
        assert not kwargs.get("shell")
        assert command[-2] == "--native-dialog"
        path.with_name("response.json").write_text(json.dumps({"value": selected}),
                                                   encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(dialog.subprocess, "run", fake_run)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(dialog.run_dialog, "open", title="Wybierz mapę",
                             initialdir=str(tmp_path), filetypes=(("MAP", "*.MAP"),)).result()
    assert result == selected
    assert requests[0]["operation"] == "open"
    assert requests[0]["options"]["initialdir"] == str(tmp_path)


def test_tcl_crash_does_not_close_editor_or_accept_partial_response(monkeypatch, tmp_path):
    raw = MapBuilder().object("5310", "A", {"A1": "1"}).build()
    ws = PreviewWorkspace()
    ws.load_map(raw, "already-open.MAP")
    state = ws.editing_status()
    path = tmp_path / "map.MAP"
    path.write_bytes(raw)
    native = picker.NativeMapPicker(ws, settings=tmp_path / "prefs.json")

    def crashed(command, **kwargs):
        # Even if the dialog selected a path before its Tcl runtime crashed,
        # ignore the result of an unsuccessful process.
        Path(command[-1]).with_name("response.json").write_text(
            json.dumps({"value": str(path)}), encoding="utf-8")
        return SimpleNamespace(returncode=0x80000003)

    monkeypatch.setattr(dialog.subprocess, "run", crashed)
    with pytest.raises(RuntimeError, match="standardowego okna"):
        native.open_map()
    assert ws.editing_status() == state
    assert ws.export_copy(state["documentToken"])[1] == raw
    assert path.read_bytes() == raw

    def success(command, **kwargs):
        Path(command[-1]).with_name("response.json").write_text(
            json.dumps({"value": str(path)}), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(dialog.subprocess, "run", success)
    assert native.open_map()["metadata"]["objectCount"] == 1
    assert path.read_bytes() == raw


def test_timeout_or_missing_response_releases_dialog_lock(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])

    monkeypatch.setattr(dialog.subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="czas oczekiwania"):
        dialog.run_dialog("open")
    monkeypatch.setattr(dialog.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0))
    with pytest.raises(RuntimeError, match="odebrać odpowiedzi"):
        dialog.run_dialog("open")
    assert not dialog._LOCK.locked()


def test_helper_only_allows_dialog_operations(monkeypatch, tmp_path):
    directory = tmp_path / "geostudio-dialog-test"
    directory.mkdir()
    request = directory / "request.json"
    shown = []
    def show(operation, options):
        shown.append((operation, options))
        return ["a.LAY", "b.SYM"]
    monkeypatch.setattr(dialog, "_show_dialog", show)
    for payload in (
        {"operation": "open_map", "options": {}},
        {"operation": "open", "options": {"command": "bad"}},
        {"operation": "save", "options": {"confirmoverwrite": "yes"}},
    ):
        request.write_text(json.dumps(payload), encoding="utf-8")
        assert dialog.handle_request(request) == 1
        assert not shown
        assert not request.with_name("response.json").exists()
    request.write_text(json.dumps({"operation": "multiple", "options": {"title": "Biblioteki"}}),
                       encoding="utf-8")
    assert dialog.handle_request(request) == 0
    assert json.loads(request.with_name("response.json").read_bytes()) == {"value": ["a.LAY", "b.SYM"]}


def test_editor_picker_never_constructs_tk_roots():
    source = Path(picker.__file__).read_text(encoding="utf-8")
    assert "import tkinter" not in source
    assert "from tkinter" not in source
    assert "tk.Tk(" not in source
    assert "run_dialog(" in source

def test_raster_directory_is_independent_persisted_and_shared_between_tabs(monkeypatch, tmp_path):
    maps = tmp_path / "Mapy"
    rasters = tmp_path / "Rastry Łódź"
    other = tmp_path / "Inne rastry"
    for folder in (maps, rasters, other):
        folder.mkdir()
    settings = tmp_path / "preferences.json"
    picker.save_last_map_directory(settings, maps)
    picker.save_appearance_preference(settings, "light", "#112233")
    jpg = rasters / "plan.JpG"
    jpg.write_bytes(b"test raster")
    jpg.with_suffix(".jgw").write_text("1\n0\n0\n-1\n1\n1\n")
    pdf = other / "arkusz.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    bad = maps / "bad.txt"
    bad.write_bytes(b"bad")
    calls = []
    selected = iter([str(jpg), "", str(bad), str(pdf), ""])
    def choose(operation, **options):
        assert operation == "open"
        calls.append(options["initialdir"])
        return next(selected)
    monkeypatch.setattr(picker, "run_dialog", choose)
    first = picker.NativeMapPicker(PreviewWorkspace(), settings=settings)
    first._source_path = maps / "map.MAP"
    result = first.open_raster()
    assert result["world"]["name"] == "plan.jgw"
    assert result["world"]["text"].splitlines() == ["1", "0", "0", "-1", "1", "1"]
    assert picker.read_last_raster_directory(settings) == str(rasters)
    reopened = picker.NativeMapPicker(PreviewWorkspace(), settings=settings)
    reopened._source_path = maps / "different.MAP"
    assert reopened.open_raster() == {"cancelled": True}
    with pytest.raises(ValueError):
        reopened.open_raster()
    assert picker.read_last_raster_directory(settings) == str(rasters)
    assert reopened.open_raster()["name"] == pdf.name
    assert picker.read_last_raster_directory(settings) == str(other)
    pdf.unlink()
    other.rmdir()
    assert reopened.open_raster() == {"cancelled": True}
    assert calls == [str(maps), str(rasters), str(rasters), str(rasters), str(maps)]
    assert picker.read_last_map_directory(settings) == str(maps)
    assert picker.read_appearance_preference(settings) == {"theme": "light", "mapBackground": "#112233"}
