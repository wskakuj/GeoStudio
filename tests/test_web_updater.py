"""Aktualizator: porównanie wersji i decyzja o aktualizacji (bez sieci)."""
from __future__ import annotations

import json

import pytest

from geostudio.web_app import updater


@pytest.mark.parametrize("latest,current,expected", [
    ("v2.0.1", "2.0.0", True),
    ("v2.0.0", "2.0.0", False),
    ("v1.9.9", "2.0.0", False),
    ("2.0.10", "2.0.9", True),
    ("v2.1", "2.0.9", True),
    ("preview.8", "2.0.0", False),
    ("", "2.0.0", False),
])
def test_is_newer(latest, current, expected):
    assert updater.is_newer(latest, current) is expected


def test_parse_version_ignores_prefixes():
    assert updater.parse_version("v2.0.10-preview") == (2, 0, 10)
    assert updater.parse_version(None) == (0,)


def _release(tag, assets):
    return {"tag_name": tag, "body": "nota", "html_url": "https://example/rel",
            "assets": assets}


def test_check_for_update_returns_installer(monkeypatch):
    monkeypatch.setattr(updater, "fetch_latest_release",
                        lambda timeout=6.0: _release("v2.0.1", [
                            {"name": "notes.txt", "browser_download_url": "u0", "size": 1},
                            {"name": "GeoStudio2-Setup-2.0.1-x64.exe",
                             "browser_download_url": "u1", "size": 42},
                        ]))
    info = updater.check_for_update(current="2.0.0")
    assert info is not None
    assert info["version"] == "v2.0.1"
    assert info["assetName"].endswith(".exe")
    assert info["assetUrl"] == "u1"
    assert info["size"] == 42


def test_check_for_update_none_when_current(monkeypatch):
    monkeypatch.setattr(updater, "fetch_latest_release",
                        lambda timeout=6.0: _release("v2.0.0", []))
    assert updater.check_for_update(current="2.0.0") is None


def test_check_for_update_swallows_network_errors(monkeypatch):
    def boom(timeout=6.0):
        raise OSError("brak sieci")
    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    assert updater.check_for_update(current="2.0.0") is None


def test_only_signed_updater_can_install():
    from geostudio.web_app import secure_update

    # The release-information module cannot act as an unsigned fallback.
    for entry_point in ("download_installer", "launch_installer",
                        "build_update_script", "start_update"):
        assert not hasattr(updater, entry_point)
    assert callable(secure_update.prepare_update)
    assert callable(secure_update.launch_prepared)


def test_tabs_bridge_exposes_update_methods():
    """Pasek zakładek woła mostek bez document_id — metody muszą tam być."""
    from geostudio.web_app.documents import DocumentNativeBridge
    assert callable(getattr(DocumentNativeBridge, "check_update", None))
    assert callable(getattr(DocumentNativeBridge, "install_update", None))


def test_tabs_badge_waits_for_the_bridge():
    from pathlib import Path
    js = Path("geostudio/web_app/static/tabs.js").read_text(encoding="utf-8")
    assert "function waitForBridge(" in js
    assert "pywebview?.api" in js
    assert "Mostek aplikacji nie jest gotowy" in js


def test_update_dialog_is_modal_with_explicit_choices():
    from pathlib import Path
    static = Path("geostudio/web_app/static")
    tabs = (static / "tabs.js").read_text(encoding="utf-8")
    html = (static / "tabs.html").read_text(encoding="utf-8")
    css = (static / "tabs.css").read_text(encoding="utf-8")

    # Okno aktualizacji ma być modalne i własne, nie systemowy confirm.
    assert "async function showUpdatePrompt(bridge,info)" in tabs
    assert "await showUpdatePrompt(bridge,info)" in tabs
    prompt = tabs.split("async function showUpdatePrompt(", 1)[1].split(
        "function waitForBridge(", 1
    )[0]
    assert "dialog.showModal()" in prompt
    assert "confirm(" not in prompt
    assert "if(!await askUpdateChoice(dialog)){dialog.close();return;}" in prompt
    assert 'id="update-dialog" class="update-card"' in html
    assert 'id="update-install">Pobierz i zainstaluj</button>' in html
    assert 'id="update-later">Nie teraz</button>' in html
    assert ".update-card" in css and ".update-actions" in css
    assert ".update-card::backdrop" in css


def test_startup_check_shows_no_tk_dialog():
    """Start nie może pokazywać okna Tk — informuje karta w aplikacji."""
    from pathlib import Path
    source = Path("geostudio/web_app/__main__.py").read_text(encoding="utf-8")
    assert "_ask_update" not in source
    assert "set_pending_update" in source
    assert "updater_ask_yes_no" not in source


def test_version_endpoint_reports_pending_update():
    from fastapi.testclient import TestClient
    from geostudio.web_app.server import create_app
    from geostudio.web_app import updater
    updater.set_pending_update({"version": "9.9.9", "assetUrl": "https://x/y.exe"})
    try:
        payload = TestClient(create_app()).get("/version").json()
        assert payload["update"]["available"] is True
        assert payload["update"]["version"] == "9.9.9"
    finally:
        updater.set_pending_update(None)
    assert TestClient(create_app()).get("/version").json()["update"] is None


@pytest.mark.parametrize("assets", [
    [],
    [{"name": "GeoStudio2-Setup-2.0.97-x64.exe", "browser_download_url": "old"}],
    [{"name": "another-tool.exe", "browser_download_url": "unrelated"}],
    [{"name": "GeoStudio2-Setup-2.0.98-x64.exe"}],
])
def test_reject_release_without_matching_installer(monkeypatch, assets):
    monkeypatch.setattr(updater, "fetch_latest_release",
                        lambda timeout=6.0: _release("v2.0.98", assets))
    assert updater.check_for_update(current="2.0.97") is None


def test_selects_exact_installer_not_first_exe(monkeypatch):
    monkeypatch.setattr(updater, "fetch_latest_release",
                        lambda timeout=6.0: _release("v2.0.99", [
                            {"name": "GeoStudio2-Setup-2.0.97-x64.exe",
                             "browser_download_url": "old"},
                            {"name": "GeoStudio2-Setup-2.0.99-x64.exe",
                             "browser_download_url": "correct"},
                        ]))
    info = updater.check_for_update(current="2.0.97")
    assert info["assetUrl"] == "correct"


def test_release_versions_match():
    from pathlib import Path
    from tools.windows.check_release import check_source
    from geostudio import __version__
    assert check_source(Path(__file__).resolve().parents[1], "v" + __version__) == __version__
