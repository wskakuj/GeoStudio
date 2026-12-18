"""Read-only release metadata and version state. Installation lives in secure_update."""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request

GITHUB_USER = "wskakuj"
GITHUB_REPO = "GeoStudio"
USER_AGENT = "GeoStudio-Updater"
API_LATEST = f"https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}/releases/latest"
RELEASE_TAG_PATTERN = re.compile(r"v?(\d+\.\d+\.\d+)")


_VERSION_PREFIX = re.compile(r"^\s*v?(\d+(?:\.\d+)*)")


def parse_version(value: str) -> tuple[int, ...]:
    """'v2.0.10' -> (2, 0, 10); bierze tylko wiodący numer wersji.

    Tag bez numeru na początku (np. 'preview.8') nie jest wersją i nie
    może zostać uznany za nowszy od 2.0.0.
    """
    match = _VERSION_PREFIX.match(str(value or ""))
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


# Musi być zgodna z pyproject.toml; używana, gdy metadane pakietu nie są
# spakowane (PyInstaller kopiuje je przez --copy-metadata geostudio-pl).
FALLBACK_VERSION = "2.0.185"


def current_version() -> str:
    """Wersja z metadanych pakietu, z bezpiecznym fallbackiem."""
    try:
        from importlib.metadata import version
        return version("geostudio-pl")
    except Exception:
        return FALLBACK_VERSION


def fetch_latest_release(timeout: float = 6.0) -> dict:
    """Zwraca dict z API GitHuba (tag_name, body, assets, html_url)."""
    request = urllib.request.Request(API_LATEST, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise ValueError("Odpowiedź GitHuba bez numeru wersji.")
    return data


def installer_asset(release: dict) -> dict | None:
    """Instalator Inno Setup musi odpowiadać dokładnie wersji tagu."""
    match = RELEASE_TAG_PATTERN.fullmatch(str(release.get("tag_name") or ""))
    if match is None:
        return None
    expected = f"GeoStudio2-Setup-{match.group(1)}-x64.exe"
    for asset in release.get("assets") or []:
        if (str(asset.get("name") or "") == expected
                and asset.get("browser_download_url")):
            return asset
    return None


def check_for_update(current: str | None = None, timeout: float = 6.0) -> dict | None:
    """None = brak nowszej wersji albo błąd sieci; dict = dostępna aktualizacja."""
    current = current or current_version()
    try:
        release = fetch_latest_release(timeout=timeout)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, OSError, json.JSONDecodeError):
        return None
    latest = str(release.get("tag_name") or "")
    if not latest or not is_newer(latest, current):
        return None
    asset = installer_asset(release)
    if asset is None:
        # Do not offer a mislabeled release (e.g. tag 2.0.98 with 2.0.97
        # installer), or the user will reinstall the same version forever.
        return None
    return {
        "version": latest,
        "current": current,
        "notes": str(release.get("body") or "")[:4000],
        "page": str(release.get("html_url") or ""),
        "assetName": str(asset.get("name")) if asset else "",
        "assetUrl": str(asset.get("browser_download_url")) if asset else "",
        "size": int(asset.get("size") or 0) if asset else 0,
    }


_PENDING_UPDATE: dict | None = None


def set_pending_update(info: dict | None) -> None:
    """Zapamiętuje wynik sprawdzenia z startu, żeby pokazać go w interfejsie."""
    global _PENDING_UPDATE
    _PENDING_UPDATE = dict(info) if info else None


def pending_update() -> dict | None:
    """Informacja o dostępnej aktualizacji znalezionej przy starcie."""
    if not _PENDING_UPDATE:
        return None
    return {"version": _PENDING_UPDATE.get("version", ""),
            "available": bool(_PENDING_UPDATE.get("assetUrl"))}


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
