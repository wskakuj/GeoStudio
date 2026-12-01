"""„Cały czas pobieranie” — stan musi się kończyć, a błędy nie mogą się zapętlać."""
from __future__ import annotations

from pathlib import Path

from geostudio.web_app import underlay_wms

JS = Path("geostudio/web_app/static/map.js").read_text(encoding="utf-8")


def test_error_status_is_visible_in_the_summary():
    assert 'błąd(y) pobierania — szczegóły w panelu Rastry i WMS’y.' in JS


def test_jpeg_first_only_for_ortho():
    """Warstwy wektorowe (KIEG) i własne serwery potrzebują PNG z alfą."""
    assert underlay_wms._attempts_for("standard")[0][1] == "image/jpeg"
    assert underlay_wms._attempts_for("kieg")[0][1] == "image/png"
    assert underlay_wms._attempts_for("custom")[0][1] == "image/png"
