"""Official GeoStudio updater: signed release, verified bytes, no forced exit."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import firebase_settings, updater
from .update_manifest import (
    MANIFEST_NAME, MAX_MANIFEST_SIZE, REPOSITORY, public_key, release_url,
    verify_manifest, version_tuple,
)

API_LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
MAX_API_SIZE = 512 * 1024
DOWNLOAD_HOSTS = frozenset({
    "github.com", "api.github.com", "release-assets.githubusercontent.com",
    "objects.githubusercontent.com", "github-releases.githubusercontent.com",
})


class UpdateError(RuntimeError):
    """User-facing, sanitized update failure."""


def configured_key() -> str:
    # Never accept a key from environment variables at runtime.
    value = getattr(firebase_settings, "UPDATE_PUBLIC_KEY", "")
    try:
        public_key(value)
    except ValueError:
        return ""
    return value


def available_on_platform() -> bool:
    return os.name == "nt" and updater.is_frozen() and bool(configured_key())


def installed_executable() -> Path | None:
    """Refuse portable/unregistered copies; preserve the existing directory."""
    if not available_on_platform():
        return None
    import winreg
    exe = Path(sys.executable).resolve()
    if exe.name.lower() != "geostudio2.exe":
        return None
    key = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{A755B3EB-320E-4139-8A44-FA5FB6912C9A}_is1"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as record:
                    location, _ = winreg.QueryValueEx(record, "InstallLocation")
                expected = (Path(location) / "GeoStudio2.exe").resolve()
                if os.path.normcase(str(expected)) == os.path.normcase(str(exe)):
                    return exe
            except (OSError, ValueError, TypeError):
                continue
    return None


def _trusted_url(url: str) -> bool:
    try:
        parts = urllib.parse.urlsplit(url)
        return (parts.scheme == "https" and parts.hostname in DOWNLOAD_HOSTS
                and parts.port in (None, 443) and not parts.username
                and not parts.password and not parts.fragment)
    except ValueError:
        return False


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted_url(newurl):
            raise UpdateError("Odrzucono przekierowanie poza zaufaną usługę GitHub.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, timeout=15):
    if not _trusted_url(url):
        raise UpdateError("Nieprawidłowy adres aktualizacji.")
    opener = urllib.request.build_opener(_GitHubRedirect())
    request = urllib.request.Request(url, headers={
        "User-Agent": "GeoStudio-Signed-Updater",
        "Accept-Encoding": "identity",
    })
    return opener.open(request, timeout=timeout)


def _read(url, limit):
    with _open(url) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("Odpowiedź aktualizacji jest zbyt duża.")
    return data


def check(current=None, key=None):
    """Only newer, signed, stable releases from this repository are eligible."""
    key = configured_key() if key is None else key
    if not key:
        raise UpdateError("Brak klucza weryfikacji aktualizacji.")
    current = updater.current_version() if current is None else current
    try:
        current_number = version_tuple(current)
        release = json.loads(_read(API_LATEST, MAX_API_SIZE))
        if not isinstance(release, dict):
            raise ValueError("Invalid release.")
        if release.get("draft") or release.get("prerelease"):
            return None
        tag = release.get("tag_name")
        if not isinstance(tag, str) or not tag.startswith("v"):
            raise ValueError("Invalid release tag.")
        version = tag[1:]
        if version_tuple(version) <= current_number:
            return None
        manifest_url = release_url(version, MANIFEST_NAME)
        assets = release.get("assets")
        if not isinstance(assets, list):
            raise ValueError("Invalid release assets.")
        manifests = [a for a in assets if isinstance(a, dict) and a.get("name") == MANIFEST_NAME]
        if len(manifests) != 1 or manifests[0].get("browser_download_url") != manifest_url:
            raise ValueError("Missing signed manifest.")
        raw = _read(manifest_url, MAX_MANIFEST_SIZE)
        payload = verify_manifest(raw, key)
        if payload["version"] != version:
            raise ValueError("Manifest version mismatch.")
        url = release_url(version, payload["asset"])
        installers = [a for a in assets if isinstance(a, dict) and a.get("name") == payload["asset"]]
        if (len(installers) != 1 or installers[0].get("browser_download_url") != url
                or installers[0].get("size") != payload["size"]):
            raise ValueError("Installer metadata mismatch.")
        return {"current": current, "version": version, "manifest": raw, "assetUrl": url,
                "size": payload["size"], "sha256": payload["sha256"]}
    except UpdateError:
        raise
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise UpdateError("Nie udało się potwierdzić podpisanej aktualizacji.") from exc


def download_verified(info, directory: Path, *, key=None, current=None) -> Path:
    """Revalidate the signature and hash every byte before any execution."""
    key = configured_key() if key is None else key
    current = updater.current_version() if current is None else current
    try:
        payload = verify_manifest(info["manifest"], key)
        if version_tuple(payload["version"]) <= version_tuple(current):
            raise ValueError("Not a newer release.")
        url = release_url(payload["version"], payload["asset"])
        target = directory / payload["asset"]
        digest = hashlib.sha256()
        received = 0
        deadline = time.monotonic() + 600
        with _open(url, timeout=30) as response, target.open("xb") as output:
            while chunk := response.read(1024 * 1024):
                received += len(chunk)
                if received > payload["size"] or time.monotonic() > deadline:
                    raise ValueError("Installer size or download deadline exceeded.")
                digest.update(chunk)
                output.write(chunk)
        if received != payload["size"] or digest.hexdigest() != payload["sha256"]:
            raise ValueError("Installer checksum mismatch.")
        return target
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise UpdateError("Pobrany instalator nie przeszedł weryfikacji. Nie zostanie uruchomiony.") from exc


def _ps(value):
    return "'" + str(value).replace("'", "''") + "'"


def installation_script(target: Path, exe: Path, digest: str, size: int) -> str:
    # Only local verified data enters this script. No download or untrusted
    # release text is executed by PowerShell. Never kill a GeoStudio process.
    return "\n".join((
        "$ErrorActionPreference = 'Stop'",
        "$target = " + _ps(target),
        "$exe = " + _ps(exe),
        "$digest = " + _ps(digest),
        "$size = " + str(int(size)),
        r"""
Add-Type -AssemblyName System.Windows.Forms
try {
    $deadline = (Get-Date).AddMinutes(10)
    while (Get-Process -Name GeoStudio2 -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $deadline) {
            throw 'Zamknij wszystkie okna GeoStudio i ponow aktualizacje.'
        }
        Start-Sleep -Seconds 1
    }
    # Recheck the staged file just before execution.
    if ((Get-Item -LiteralPath $target).Length -ne $size -or
        (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash -ine $digest) {
        throw 'Instalator nie przeszedl kontroli integralnosci.'
    }
    $dir = Split-Path -Parent $exe
    $dirArg = '/DIR="' + $dir + '"'
    $process = Start-Process -FilePath $target -ArgumentList '/SILENT','/NOCLOSEAPPLICATIONS','/NORESTART',$dirArg -PassThru
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw 'Instalacja nie zostala zakonczona.' }
    if (Test-Path -LiteralPath $exe) {
        # A new frozen instance must not inherit the previous bundle state.
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        Start-Process -FilePath $exe
    }
} catch {
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message,
        'GeoStudio - aktualizacja') | Out-Null
} finally {
    # Remove only this staged file and its private temporary directory.
    Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Split-Path -Parent $target) -ErrorAction SilentlyContinue
}
""",
    ))


def schedule(info, exe: Path, clean):
    """Download while the editor stays open; install after normal exit.

    clean is an application-side check of every open document, before and
    after download. The installer will not force-close another instance.
    """
    if not available_on_platform() or installed_executable() != exe:
        raise UpdateError("Aktualizator wymaga zainstalowanej wersji GeoStudio.")
    if not clean():
        raise UpdateError("Zapisz wszystkie otwarte mapy przed aktualizacją.")
    directory = Path(tempfile.mkdtemp(prefix="geostudio-signed-update-"))
    try:
        target = download_verified(info, directory)
        payload = verify_manifest(info["manifest"], configured_key())
        if not clean():
            raise UpdateError("Podczas pobierania zmieniono mapę. Zapisz ją przed aktualizacją.")
        script = installation_script(target, exe, payload["sha256"], payload["size"])
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        return subprocess.Popen(
            [str(powershell), "-NoProfile", "-STA", "-EncodedCommand", encoded],
            close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
