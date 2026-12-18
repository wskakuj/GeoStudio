"""HTTPS-only client for the independent GeoStudio Share Cloudflare Worker.

The Firebase ID token stays in the Python process. Local browser JS never
receives it. Never follow redirects with credentials and never use a URL from
a map or from an incoming local HTTP request.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

from . import firebase_settings

MAX_REPLY_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
SHARE_ID = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
NOTE_ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
ARCHIVE_PATH = re.compile(
    r"/api/shares/[A-Za-z0-9_-]{20,64}/archive(?:\?after=[0-9]{1,16}&until=[0-9]{1,16})?"
)
INBOX_PATH = re.compile(
    r"/api/shares/inbox\?filter=(?:all|pending|reviewed|unread)(?:&cursor=[0-9]{1,15}%3A"
    + NOTE_ID.pattern + r")?"
)
THREAD_PATH = re.compile(
    r"/api/shares/[A-Za-z0-9_-]{20,64}/notes/(?P<note>" + NOTE_ID.pattern
    + r")(?P<operation>/seen|/locate|/review)?"
)


class ShareError(ValueError):
    pass


def share_base_url() -> str:
    url = str(getattr(firebase_settings, "SHARE_URL", "") or "").strip()
    if not getattr(sys, "frozen", False):
        url = os.environ.get("GEOSTUDIO_SHARE_URL", url).strip()
    if not url:
        return ""
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".workers.dev")
            or parsed.hostname == "workers.dev"
            or parsed.port not in (None, 443) or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")):
        raise ShareError("Adres GeoStudio Share musi być poprawną usługą HTTPS *.workers.dev.")
    return parsed.scheme + "://" + parsed.hostname


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call_share(method: str, path: str, identity: str, payload=None) -> dict:
    base = share_base_url()
    if not base:
        raise ShareError("GeoStudio Share nie jest skonfigurowane w tej wersji programu.")
    thread = THREAD_PATH.fullmatch(path)
    thread_allowed = bool(thread and method in {
        None: {"GET", "POST"}, "/seen": {"POST"}, "/locate": {"GET"}, "/review": {"POST"},
    }[thread["operation"]])
    if (method not in {"GET", "POST", "DELETE", "PATCH"}
            or not (re.fullmatch(r"/api/shares(?:/[A-Za-z0-9_-]{20,64})?", path)
                    or method == "GET" and (
                        path == "/api/shares/notifications" or ARCHIVE_PATH.fullmatch(path)
                        or INBOX_PATH.fullmatch(path)
                        or re.fullmatch(r"/api/shares/[A-Za-z0-9_-]{20,64}/notes", path))
                    or thread_allowed)):
        raise ShareError("Nieprawidłowa operacja udostępniania.")
    if not isinstance(identity, str) or not identity:
        raise ShareError("Zaloguj się do GeoStudio w trybie online.")
    body = (json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            .encode("utf-8") if payload is not None else None)
    if body is not None and len(body) > MAX_UPLOAD_BYTES + 2048:
        raise ShareError("Podgląd mapy przekracza dozwolony rozmiar 5 MB.")
    request = urllib.request.Request(
        base + path, data=body, method=method,
        headers={"Authorization": "Bearer " + identity,
                 "Accept": "application/json",
                 "Content-Type": "application/json",
                 "User-Agent": "GeoStudioShare/1.0"})
    try:
        try:
            import certifi
            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = ssl.create_default_context()
        opener = urllib.request.build_opener(
            _NoRedirect(), urllib.request.HTTPSHandler(context=context))
        limit = (MAX_UPLOAD_BYTES + 64 * 1024
                 if thread and thread["operation"] == "/locate" else MAX_REPLY_BYTES)
        with opener.open(request, timeout=15) as result:
            raw = result.read(limit + 1)
        if len(raw) > limit:
            raise ShareError("Odpowiedź usługi Share jest zbyt duża.")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read(4096)).get("detail", "")
        except (ValueError, AttributeError, UnicodeError):
            detail = ""
        if not isinstance(detail, str) or len(detail) > 250:
            detail = ""
        if error.code == 401:
            raise ShareError("Sesja Firebase wymaga odświeżenia. Sprawdź połączenie z internetem.") from None
        if error.code == 403:
            raise ShareError("Konto nie ma uprawnień do tej publikacji.") from None
        if error.code in (400, 409, 410, 413, 429):
            raise ShareError(detail or "Nie udało się opublikować mapy.") from None
        if error.code == 404:
            raise ShareError("Nie znaleziono udostępnionej mapy.") from None
        raise ShareError("Usługa GeoStudio Share jest niedostępna.") from None
    except (OSError, ssl.SSLError, ValueError, UnicodeError) as error:
        if isinstance(error, ShareError):
            raise
        raise ShareError("Brak połączenia z GeoStudio Share lub błędna odpowiedź.") from None
