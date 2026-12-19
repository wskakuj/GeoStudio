"""Local-only FastAPI service for GeoStudio 2.0 preview.

No filesystem paths are accepted over HTTP. The user selects .MAP files in the
browser and sends their bytes; the verified parser reads them in memory only.
"""
from __future__ import annotations

from hashlib import sha256
from html import escape
from pathlib import Path
from urllib.parse import unquote, quote
from io import BytesIO
from zipfile import ZipFile,ZIP_STORED
import secrets
from threading import Lock
from contextlib import asynccontextmanager
from contextvars import ContextVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from .data import (
    PreviewWorkspace, MAX_MAP_BYTES, MAX_STYLES_BYTES, MAX_RENDER_FEATURES,
)
from .underlay_wms import (list_layers as wms_layers,
                           map_image as wms_map_image)
from .underlay_raster import prepare_raster, fit_gcp_payload, auto_gcp_payload, MAX_RASTER_BYTES
from .underlay_crs import verified_prj_epsg, convert_point, MAX_PRJ
from . import raster_memory
from .raster_a1_cache import (RasterA1Cache, RasterOCRBusy, RasterPreviewMissing,
                              raster_digest)
from .tile_exports import MAX_TILE_BYTES
from .documents import DocumentRegistry, ScopedAttribute, make_session, MAX_DOCUMENTS
from .native_picker import (preference_file, read_appearance_preference,
                            save_appearance_preference, read_number_size, save_number_size,
                            read_shortcut_preferences, save_shortcut_preferences)
from starlette.concurrency import run_in_threadpool
import json


ROOT = Path(__file__).resolve().parent / "static"
UPLOAD_CHUNK = 1024 * 1024


def create_app(workspace: PreviewWorkspace | None = None, *,
               multi_document: bool = False, access_gate=None,
               recovery_enabled: bool = False) -> FastAPI:
    raster_a1_cache = RasterA1Cache()
    comparison_lock = Lock()
    auto_calibration_lock = Lock()
    auto_progress_lock = Lock()
    auto_progress = {}

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            raster_a1_cache.close()

    app = FastAPI(title="GeoStudio 2.0 — local preview", docs_url=None,
                  redoc_url=None, openapi_url=None, lifespan=lifespan)
    # Preserve the standalone single-document API for existing integrations.
    # The desktop launcher enables the tab shell; every tab is a separate
    # workspace, history, tile store and native file picker.
    registry = DocumentRegistry(workspace,recovery_enabled=recovery_enabled) if multi_document else None
    base = make_session(None if multi_document else workspace)
    current = ContextVar("geostudio_document", default=base)
    state = ScopedAttribute(current, "workspace")
    tiles = ScopedAttribute(current, "tile_exports")
    token = secrets.token_urlsafe(32)
    app.state.workspace = base.workspace
    app.state.api_token = token
    app.state.tile_exports = base.tile_exports
    app.state.documents = registry
    app.state.raster_a1_cache = raster_a1_cache

    @app.middleware("http")
    async def local_only(request: Request, next_handler):
        # Protect against DNS rebinding into the local service.
        host = (request.headers.get("host") or "").split(":")[0].lower()
        if host not in {"127.0.0.1", "localhost", "testserver"}:
            return JSONResponse({"detail": "Host spoza localhost."}, status_code=403)
        if request.url.path.startswith("/api/"):
            if not secrets.compare_digest(
                request.headers.get("x-geostudio-token", ""), token
            ):
                return JSONResponse({"detail": "Brak dostępu."}, status_code=403)
        if access_gate is not None and request.url.path.startswith("/api/"):
            if not access_gate.allows_http(request.method, request.url.path):
                return JSONResponse({"detail": "Brak aktywnego dostępu. Zapisz otwarte mapy."},
                                    status_code=403)
        scope = None
        if request.url.path.startswith("/api/"):
            key = request.headers.get("x-geostudio-document")
            if key:
                if registry is None:
                    return JSONResponse({"detail": "Zakładki niedostępne."}, status_code=404)
                try:
                    session = registry.get(key)
                except KeyError:
                    return JSONResponse({"detail": "Zakładka mapy została zamknięta."}, status_code=404)
                scope = current.set(session)
            elif registry is not None and not (
                request.url.path.startswith("/api/documents") or
                request.url.path in {"/api/appearance","/api/preferences/shortcuts"} or
                    request.url.path.startswith("/api/share")
            ):
                return JSONResponse({"detail": "Brak identyfikatora zakładki."}, status_code=400)
        tracked = False
        try:
            # The update reservation blocks new writes and native calls, not
            # read-only rendering or status requests. An ongoing write is
            # counted until the handler has finished.
            if (registry is not None
                    and request.method not in {"GET", "HEAD", "OPTIONS"}
                    and (request.url.path.startswith("/api/") or
                         request.url.path.startswith("/auth/"))):
                if not registry.begin_operation():
                    return JSONResponse({"detail": "Trwa aktualizacja GeoStudio."}, status_code=409)
                tracked = True
            response = await next_handler(request)
            if (tracked and scope is not None and registry.recovery_enabled and
                    response.status_code < 400):
                current.get().queue_recovery()
        finally:
            if tracked:
                registry.end_operation()
            if scope is not None:
                current.reset(scope)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        # Only our own tab shell can frame a scoped editor. Keep cross-site
        # framing blocked; the standalone editor retains its original policy.
        if registry is not None and request.url.path.startswith("/document/"):
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data: blob:; connect-src 'self'; "
                "object-src 'none'; frame-ancestors 'self'; base-uri 'none'"
            )
        elif registry is not None and request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "frame-src 'self'; img-src 'self' data: blob:; connect-src 'self'; "
                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
            )
        elif request.url.path == "/viewer.html":
            # Share preview runs in an opaque sandboxed frame inside the
            # local desktop shell. Only localhost may frame this static page.
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data: https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/StandardResolution; "
                "connect-src 'self'; "
                "object-src 'none'; frame-ancestors 'self'; base-uri 'none'"
            )
        elif request.url.path == "/next":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "connect-src 'self'; object-src 'none'; "
                "frame-ancestors 'none'; base-uri 'none'"
            )
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data: blob:; connect-src 'self'; "
                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
            )
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index():
        template = (ROOT / ("tabs.html" if registry is not None else "index.html")).read_text(encoding="utf-8")
        return HTMLResponse(template.replace(
            "__GEOSTUDIO_LOCAL_TOKEN__", escape(token, quote=True)))

    @app.get("/document/{document_id}", response_class=HTMLResponse)
    async def document_editor(document_id: str):
        if registry is None:
            raise HTTPException(404, "Zakładki niedostępne.")
        try:
            registry.get(document_id)
        except KeyError as exc:
            raise HTTPException(404, "Zakładka mapy została zamknięta.") from exc
        template = (ROOT / "index.html").read_text(encoding="utf-8")
        template = template.replace(
            "</head>", '<meta name="geostudio-document" content="' +
            escape(document_id, quote=True) + '">\n</head>', 1)
        return HTMLResponse(template.replace(
            "__GEOSTUDIO_LOCAL_TOKEN__", escape(token, quote=True)))

    @app.get("/tabs.css")
    async def tab_styles():
        return FileResponse(ROOT / "tabs.css", media_type="text/css")

    @app.get("/tabs.js")
    async def tab_javascript():
        return FileResponse(ROOT / "tabs.js", media_type="text/javascript")

    @app.get("/admin.js")
    async def admin_javascript():
        return FileResponse(ROOT / "admin.js", media_type="text/javascript")

    @app.get("/admin.css")
    async def admin_styles():
        return FileResponse(ROOT / "admin.css", media_type="text/css")

    @app.get("/viewer.html")
    async def share_viewer_html():
        # Local read-only preview. No map data comes from this route.
        return FileResponse(ROOT / "share" / "viewer.html", media_type="text/html")

    @app.get("/viewer.js")
    async def share_viewer_script():
        return FileResponse(ROOT / "share" / "viewer.js", media_type="text/javascript")

    @app.get("/viewer.css")
    async def share_viewer_styles():
        return FileResponse(ROOT / "share" / "viewer.css", media_type="text/css")

    @app.get("/api/documents")
    async def list_documents():
        if registry is None:
            raise HTTPException(404, "Zakładki niedostępne.")
        return {"documents": registry.ids(), "limit": MAX_DOCUMENTS}

    @app.get("/api/documents/compare")
    def compare_documents(reference: str, candidate: str, code: str = "5310"):
        """Read-only comparison of two local, independent workspace snapshots."""
        from .map_compare import compare
        from shapely.errors import GEOSException
        if registry is None:
            raise HTTPException(404, "Zakładki niedostępne.")
        if reference == candidate:
            raise HTTPException(400, "Wybierz dwie różne mapy.")
        if not comparison_lock.acquire(blocking=False):
            raise HTTPException(409, "Trwa inne porównanie map.")
        try:
            if not registry.begin_operation():
                raise HTTPException(409, "Trwa aktualizacja GeoStudio.")
            try:
                first = registry.get(reference).workspace
                second = registry.get(candidate).workspace
                ref = first.comparison_snapshot(code)
                cand = second.comparison_snapshot(code)
                report = compare(ref, cand, code=code)
                if (registry.get(reference).workspace is not first or
                        registry.get(candidate).workspace is not second or
                        first.comparison_identity() != ref.identity or
                        second.comparison_identity() != cand.identity):
                    raise HTTPException(409, "Mapa zmieniła się podczas porównania. Ponów analizę.")
                return report
            except KeyError as exc:
                raise HTTPException(404, "Zakładka mapy została zamknięta.") from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            except GEOSException as exc:
                raise HTTPException(400, "Nie udało się bezpiecznie porównać geometrii.") from exc
            finally:
                registry.end_operation()
        finally:
            comparison_lock.release()

    @app.post("/api/documents", status_code=201)
    async def create_document():
        if registry is None:
            raise HTTPException(404, "Zakładki niedostępne.")
        try:
            return {"id": registry.create()}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.delete("/api/documents/{document_id}")
    async def close_document(document_id: str, discard: bool = False):
        if registry is None:
            raise HTTPException(404, "Zakładki niedostępne.")
        try:
            await run_in_threadpool(registry.close,document_id,discard=discard)
        except KeyError as exc:
            raise HTTPException(404, "Zakładka mapy została zamknięta.") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"closed": True}

    @app.get("/next", response_class=HTMLResponse)
    async def next_preview():
        """Opt-in v20 appearance test. / remains the existing GeoStudio."""
        template = (ROOT / "next" / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(template.replace(
            "__GEOSTUDIO_LOCAL_TOKEN__", escape(token, quote=True)))

    # Poza /api/: w trybie zakładek każde /api/* wymaga nagłówka dokumentu,
    # a wersja programu jest wspólna dla wszystkich map.
    @app.get("/auth/status")
    async def auth_status(request: Request):
        if not secrets.compare_digest(request.headers.get("x-geostudio-token", ""), token):
            raise HTTPException(403, "Brak dostępu.")
        return access_gate.status() if access_gate is not None else {"enabled": False, "active": True}

    @app.post("/auth/logout")
    async def auth_logout(request: Request):
        if not secrets.compare_digest(request.headers.get("x-geostudio-token", ""), token):
            raise HTTPException(403, "Brak dostępu.")
        if access_gate is None:
            raise HTTPException(404, "Logowanie niedostępne.")
        return await run_in_threadpool(access_gate.logout)

    @app.post("/auth/refresh")
    async def auth_refresh(request: Request):
        if not secrets.compare_digest(request.headers.get("x-geostudio-token", ""), token):
            raise HTTPException(403, "Brak dostępu.")
        if access_gate is None or not hasattr(access_gate, "refresh_now"):
            raise HTTPException(403, "Nie ma aktywnej sesji.")
        return await run_in_threadpool(access_gate.refresh_now)

    @app.post("/auth/admin")
    async def auth_admin(request: Request):
        from .firebase_auth import AuthDenied, AuthError
        from .firebase_admin_client import AdminAPIError
        if not secrets.compare_digest(request.headers.get("x-geostudio-token", ""), token):
            raise HTTPException(403, "Brak dostępu.")
        if (access_gate is None or not access_gate.status().get("admin")
                or not hasattr(access_gate, "admin_request")):
            raise HTTPException(403, "Panel dostępny wyłącznie online dla administratora.")
        if "application/json" not in request.headers.get("content-type", "").lower():
            raise HTTPException(400, "Nieprawidłowe żądanie.")
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 16384:
                raise HTTPException(413, "Żądanie jest za duże.")
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict) or payload.get("action") not in {
                "status", "list", "details", "create", "save", "rename_device", "reset", "delete",
                "invites_list", "invite_create", "invite_revoke", "invite_history", "invite_settings"
            }:
                raise ValueError
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(400, "Nieprawidłowe żądanie.") from None
        try:
            data = await run_in_threadpool(access_gate.admin_request, payload)
        except AdminAPIError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except AuthDenied as exc:
            raise HTTPException(403, str(exc)) from None
        except AuthError as exc:
            raise HTTPException(503, str(exc)) from None
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.get("/version")
    async def app_version():
        from . import updater
        return {"version": updater.current_version(),
                "update": updater.pending_update()}

    @app.get("/styles.css")
    async def styles():
        return FileResponse(ROOT / "styles.css", media_type="text/css")

    @app.get("/geostudio-icon.png")
    async def app_icon():
        return FileResponse(ROOT / "geostudio-icon.png", media_type="image/png")

    @app.get("/geostudio-icon@2x.png")
    async def app_icon_2x():
        return FileResponse(ROOT / "geostudio-icon@2x.png", media_type="image/png")

    @app.get("/raster_parcel_snap.js")
    async def raster_parcel_snap_js():
        return FileResponse(ROOT / "raster_parcel_snap.js", media_type="text/javascript")

    @app.get("/raster_parcel_worker.js")
    async def raster_parcel_worker_js():
        return FileResponse(ROOT / "raster_parcel_worker.js", media_type="text/javascript")

    @app.get("/raster_trace.js")
    async def raster_trace_js():
        return FileResponse(ROOT / "raster_trace.js", media_type="text/javascript")

    @app.get("/raster_trace_batch.js")
    async def raster_trace_batch_js():
        return FileResponse(ROOT / "raster_trace_batch.js", media_type="text/javascript")

    @app.get("/raster_trace_metrics.js")
    async def raster_trace_metrics_js():
        return FileResponse(ROOT / "raster_trace_metrics.js", media_type="text/javascript")

    @app.get("/raster_a1.js")
    async def raster_a1_js():
        return FileResponse(ROOT / "raster_a1.js", media_type="text/javascript")

    @app.get("/drawing_snap.js")
    async def drawing_snap_js():
        return FileResponse(ROOT / "drawing_snap.js", media_type="text/javascript")

    @app.get("/sheet.js")
    def sheet_script():
        return FileResponse(ROOT / "sheet.js", media_type="text/javascript")

    @app.get("/wms_catalog.js")
    async def wms_catalog_js():
        return FileResponse(ROOT / "wms_catalog.js", media_type="text/javascript")

    @app.get("/map.js")
    async def javascript():
        return FileResponse(ROOT / "map.js", media_type="text/javascript")

    @app.get("/floating_dialog.js")
    async def floating_dialog_js():
        return FileResponse(ROOT / "floating_dialog.js", media_type="text/javascript")

    @app.get("/api/map")
    async def metadata():
        return state.metadata()

    @app.get("/api/appearance")
    async def get_appearance():
        """Local per-user app palette; never read or mutate the MAP file."""
        return await run_in_threadpool(read_appearance_preference,
                                        preference_file())

    @app.post("/api/appearance")
    async def set_appearance(request: Request):
        try:
            payload=json.loads(await receive(request,2048))
            if not isinstance(payload,dict):
                raise ValueError("Nieprawidłowe ustawienia wyglądu.")
            return await run_in_threadpool(
                save_appearance_preference,preference_file(),
                payload.get("theme"),payload.get("mapBackground"))
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/preferences/shortcuts")
    async def get_shortcuts():
        return {"bindings":await run_in_threadpool(read_shortcut_preferences,preference_file())}

    @app.post("/api/preferences/shortcuts")
    async def set_shortcuts(request: Request):
        try:
            payload=json.loads(await receive(request,16384))
            if not isinstance(payload,dict) or set(payload)!={"bindings"}:
                raise ValueError("Nieprawidłowe ustawienia skrótów.")
            return {"bindings":await run_in_threadpool(
                save_shortcut_preferences,preference_file(),payload["bindings"])}
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/preferences/completion")
    async def get_completion_preferences():
        from .native_picker import read_completion_preferences
        return await run_in_threadpool(read_completion_preferences,preference_file())

    @app.post("/api/preferences/completion")
    async def set_completion_preferences(request: Request):
        from .native_picker import save_completion_preferences
        try:
            payload=json.loads(await receive(request,2048))
            return await run_in_threadpool(save_completion_preferences,preference_file(),payload)
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/preferences/number-size")
    async def get_number_size():
        return {"size": await run_in_threadpool(read_number_size, preference_file())}

    @app.post("/api/preferences/number-size")
    async def set_number_size(request: Request):
        try:
            payload = json.loads(await receive(request, 1024))
            if not isinstance(payload, dict) or set(payload) != {"size"}:
                raise ValueError("Nieprawidłowy rozmiar numeru.")
            return {"size": await run_in_threadpool(
                save_number_size, preference_file(), payload["size"])}
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/underlay/wms/layers")
    def underlay_wms_layers(preset: str = "standard", url: str | None = None):
        """Capabilities z Geoportalu albo z własnego serwera WMS (https)."""
        try:
            return wms_layers(preset, url)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/underlay/wms/map")
    def underlay_wms_map(preset: str, layer: str, epsg: int,
                         xmin: float, ymin: float, xmax: float, ymax: float,
                         width: int, height: int, url: str | None = None,
                         time: str | None = None, detail: bool = False):
        """Read-only image; optional bounded high-detail WMTS refinement."""
        if not state.metadata().get("loaded"):
            raise HTTPException(409, "Najpierw otwórz mapę MAP.")
        try:
            args=(preset, layer, epsg, xmin, ymin, xmax, ymax, width, height, url, time)
            image, media = wms_map_image(*args, detail=True) if detail else wms_map_image(*args)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(image, media_type=media,
                        headers={"Cache-Control": "no-store"})


    async def receive(request: Request, limit: int) -> bytes:
        header = request.headers.get("content-length")
        if header and header.isdecimal() and int(header) > limit:
            raise HTTPException(413, "Plik przekracza dozwoloną wielkość.")
        parts = []
        count = 0
        async for fragment in request.stream():
            count += len(fragment)
            if count > limit:
                raise HTTPException(413, "Plik przekracza dozwoloną wielkość.")
            parts.append(fragment)
        return b"".join(parts)

    # Share is a separate private Cloudflare service. Never make the local
    # editing API reachable from the internet. Every local call uses the
    # existing localhost X-GeoStudio-Token middleware above.
    def share_workspace(document_id):
        if registry is None:
            return base.workspace
        if not isinstance(document_id, str) or not document_id:
            raise HTTPException(400, "Wybierz otwartą mapę.")
        try:
            return registry.get(document_id).workspace
        except KeyError as exc:
            raise HTTPException(404, "Zakładka mapy została zamknięta.") from exc

    def share_options(data):
        from geostudio.coordinates import MODERN_EPSG
        from .share_snapshot import SHARE_ATTRIBUTE_ENCODINGS
        if (not isinstance(data, dict) or set(data) -
                {"documentId", "includeAttributes", "includeInventory", "includeOwnership", "allowNotes", "protectShare", "days", "attributeEncoding", "crop", "orthoEpsg"}
                or data.get("attributeEncoding", "cp1250") not in SHARE_ATTRIBUTE_ENCODINGS
                or ("crop" in data and not isinstance(data["crop"], dict))
                or ("orthoEpsg" in data and (type(data["orthoEpsg"]) is not int
                                                   or data["orthoEpsg"] not in MODERN_EPSG))
                or type(data.get("includeAttributes", False)) is not bool
                or type(data.get("includeInventory", False)) is not bool
                or type(data.get("allowNotes", False)) is not bool
                or type(data.get("protectShare", False)) is not bool
                or type(data.get("includeOwnership", False)) is not bool
                or data.get("days", 30) not in (0, 1, 7, 30)
                or type(data.get("days", 30)) is not int):
            raise HTTPException(400, "Nieprawidłowe ustawienia udostępniania.")
        return data

    def online_identity():
        from .share_client import ShareError
        from .firebase_auth import AuthDenied
        if access_gate is None or not hasattr(access_gate, "share_identity"):
            raise HTTPException(403, "Udostępnianie wymaga logowania Firebase online.")
        try:
            return access_gate.share_identity()
        except AuthDenied as exc:
            raise HTTPException(403, str(exc)) from exc

    @app.get("/api/share/config")
    async def share_config():
        from .share_client import share_base_url, ShareError
        try:
            url = share_base_url()
        except ShareError:
            url = ""
        configured = bool(url)
        return {"configured": configured, "baseUrl": url,
                "message": ("GeoStudio Share jest gotowe do publikacji."
                            if configured else
                            "Cloudflare Share nie jest skonfigurowane w tej wersji programu.")}

    @app.get("/api/share")
    async def share_list():
        from .share_client import call_share, ShareError
        identity = online_identity()
        try:
            return await run_in_threadpool(call_share, "GET", "/api/shares", identity)
        except ShareError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/share/preview")
    async def share_preview(request: Request):
        from .share_snapshot import build_snapshot
        try:
            data = share_options(json.loads(await receive(request, 4096)))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Nieprawidłowe ustawienia podglądu.") from exc
        ws = share_workspace(data.get("documentId"))
        try:
            content = await run_in_threadpool(
                build_snapshot, ws,
                include_attributes=data.get("includeAttributes", False),
                include_inventory=data.get("includeInventory", False),
                include_ownership=data.get("includeOwnership", False),
                attribute_encoding=data.get("attributeEncoding", "cp1250"),
                crop=data.get("crop"), ortho_epsg=data.get("orthoEpsg"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(content, media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="geostudio-share.json"'})

    @app.post("/api/share/publish")
    async def share_publish(request: Request):
        from .share_snapshot import build_snapshot
        from .share_client import call_share, ShareError
        identity = online_identity()
        try:
            data = share_options(json.loads(await receive(request, 4096)))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Nieprawidłowe ustawienia mapy.") from exc
        ws = share_workspace(data.get("documentId"))
        try:
            content = await run_in_threadpool(
                build_snapshot, ws,
                include_attributes=data.get("includeAttributes", False),
                include_inventory=data.get("includeInventory", False),
                include_ownership=data.get("includeOwnership", False),
                attribute_encoding=data.get("attributeEncoding", "cp1250"),
                crop=data.get("crop"), ortho_epsg=data.get("orthoEpsg"))
            if len(content) > 5 * 1024 * 1024:
                raise ValueError("Publikacja przekracza 5 MB. Wybierz mniejszy wycinek mapy.")
            return await run_in_threadpool(
                call_share, "POST", "/api/shares", identity,
                {"days": data.get("days", 30), "snapshot": json.loads(content),
                 "allowNotes": data.get("allowNotes", False),
                 "protectShare": data.get("protectShare", False)})
        except (ShareError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/share/{share_id}/notes")
    async def share_notes(share_id: str):
        from .share_client import call_share, ShareError, SHARE_ID
        if not SHARE_ID.fullmatch(share_id):
            raise HTTPException(400, "Nieprawidłowy identyfikator publikacji.")
        identity = online_identity()
        try:
            return await run_in_threadpool(
                call_share, "GET", "/api/shares/" + share_id + "/notes", identity)
        except ShareError as exc:
            raise HTTPException(400, str(exc)) from exc

    async def share_owner_route(method, path, payload=None):
        from .share_client import call_share, ShareError
        identity = online_identity()
        try:
            return await run_in_threadpool(call_share, method, path, identity, payload)
        except ShareError as exc:
            raise HTTPException(400, str(exc)) from exc

    def share_note_path(share_id, note_id):
        from .share_client import SHARE_ID, NOTE_ID
        if not SHARE_ID.fullmatch(share_id) or not NOTE_ID.fullmatch(note_id):
            raise HTTPException(400, "Nieprawidłowy identyfikator uwagi.")
        return "/api/shares/" + share_id + "/notes/" + note_id

    @app.get("/api/share/notifications")
    async def share_notifications():
        return await share_owner_route("GET", "/api/shares/notifications")

    @app.get("/api/share/inbox")
    async def share_inbox(filter: str = "all", cursor: str = ""):
        from urllib.parse import urlencode
        from .share_client import NOTE_ID
        if filter not in ("all", "pending", "reviewed", "unread"):
            raise HTTPException(400, "Nieprawidłowy filtr listy uwag.")
        params = {"filter": filter}
        if cursor:
            moment, sep, note = cursor.partition(":")
            if not sep or not moment.isascii() or not moment.isdecimal() or not 1 <= len(moment) <= 15 or not NOTE_ID.fullmatch(note):
                raise HTTPException(400, "Nieprawidłowa strona listy uwag.")
            params["cursor"] = cursor
        return await share_owner_route("GET", "/api/shares/inbox?" + urlencode(params))

    @app.get("/api/share/{share_id}/archive")
    async def share_archive(share_id: str, after: int = 0, until: int | None = None):
        from .share_client import SHARE_ID
        if not SHARE_ID.fullmatch(share_id) or not 0 <= after <= 9007199254740991 or (
                until is not None and not 0 < until <= 9007199254740991) or (after and until is None):
            raise HTTPException(400, "Nieprawidłowa strona eksportu.")
        suffix = "" if until is None else f"?after={after}&until={until}"
        return await share_owner_route("GET", "/api/shares/" + share_id + "/archive" + suffix)

    @app.get("/api/share/{share_id}/notes/{note_id}")
    async def share_thread(share_id: str, note_id: str):
        return await share_owner_route("GET", share_note_path(share_id, note_id))

    @app.post("/api/share/{share_id}/notes/{note_id}")
    async def share_thread_reply(share_id: str, note_id: str, request: Request):
        try:
            data = json.loads(await receive(request, 8192))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Nieprawidłowa odpowiedź.") from exc
        return await share_owner_route("POST", share_note_path(share_id, note_id), data)

    @app.post("/api/share/{share_id}/notes/{note_id}/seen")
    async def share_thread_seen(share_id: str, note_id: str, request: Request):
        try:
            data = json.loads(await receive(request, 1024))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Nieprawidłowa wersja powiadomienia.") from exc
        return await share_owner_route("POST", share_note_path(share_id, note_id) + "/seen", data)

    @app.post("/api/share/{share_id}/notes/{note_id}/review")
    async def share_thread_review(share_id: str, note_id: str, request: Request):
        try:
            data = json.loads(await receive(request, 1024))
            if not isinstance(data, dict) or set(data) != {"reviewed"} or type(data["reviewed"]) is not bool:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, "Nieprawidłowy status rozpatrzenia.") from exc
        return await share_owner_route("POST", share_note_path(share_id, note_id) + "/review", data)

    @app.get("/api/share/{share_id}/notes/{note_id}/locate")
    async def share_thread_locate(share_id: str, note_id: str, documents: str = ""):
        from .share_snapshot import match_note_location
        path = share_note_path(share_id, note_id)
        result = await share_owner_route("GET", path + "/locate")
        # Never pass local tab identifiers to Cloudflare; a changed map falls back
        # to the immutable published snapshot. Only the authenticated owner can locate.
        if registry is not None and len(documents) <= 1024:
            for key in dict.fromkeys(documents.split(",")[:10]):
                if not key:
                    continue
                try:
                    ws = registry.get(key).workspace
                    match = await run_in_threadpool(
                        match_note_location, ws, result.get("snapshot"), result.get("anchor"))
                except (KeyError, ValueError, TypeError):
                    continue
                if match is not None:
                    return {**result, "editor": {**match, "documentId": key}}
        return result

    @app.delete("/api/share/{share_id}")
    async def share_delete(share_id: str):
        from .share_client import call_share, ShareError, SHARE_ID
        if not SHARE_ID.fullmatch(share_id):
            raise HTTPException(400, "Nieprawidłowy identyfikator publikacji.")
        identity = online_identity()
        try:
            return await run_in_threadpool(
                call_share, "DELETE", "/api/shares/" + share_id, identity)
        except ShareError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/share/{share_id}")
    async def share_change(share_id: str, request: Request):
        from .share_client import call_share, ShareError, SHARE_ID
        if not SHARE_ID.fullmatch(share_id):
            raise HTTPException(400, "Nieprawidłowy identyfikator publikacji.")
        identity = online_identity()
        try:
            data = json.loads(await receive(request, 1024))
            if not isinstance(data, dict):
                raise ValueError
            action = data.get("action")
            if action == "rename":
                if set(data) != {"action", "name"} or not isinstance(data["name"], str):
                    raise ValueError
            elif set(data) != {"action"} or action not in ("pause", "resume", "rotate-code"):
                raise ValueError
            return await run_in_threadpool(
                call_share, "PATCH", "/api/shares/" + share_id, identity, data)
        except (ShareError, ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, ShareError)
                                else "Nieprawidłowa operacja.") from exc

    @app.post("/api/map")
    async def open_map(request: Request):
        name = unquote(request.headers.get("x-map-name", "mapa.MAP"))
        try:
            raw=await receive(request,MAX_MAP_BYTES)
            if registry is not None and registry.recovery_enabled:
                session=current.get()
                def load_upload():
                    with session.native_lock:
                        return session.native._open_uploaded(raw,name)
                return await run_in_threadpool(load_upload)
            return state.load_map(raw,name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/styles")
    async def open_styles(request: Request):
        try:
            return state.set_visual_sidecar(
                await receive(request, MAX_STYLES_BYTES))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/topology")
    async def import_reversible_topology(request: Request):
        try:
            return state.import_topology_for_open_map(
                await receive(request,MAX_STYLES_BYTES))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/cartography/library")
    async def import_cartography_library(request: Request):
        filename=unquote(request.headers.get("x-library-name",""))
        try:
            return state.set_cartographic_library(
                filename,await receive(request,8*1024*1024))
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/cartography/status")
    async def cartography_status():
        return state.cartography_status()

    @app.get("/api/cartography/catalog")
    async def cartography_catalog(limit: int = 150):
        """Actual renderer styles for representative objects of each code."""
        try:
            return state.cartography_catalog(limit)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/map/completion")
    async def map_completion(documentToken: str, revision: int,
                             preferences: str, settings: str="{}"):
        try:
            if len(preferences)>2048 or len(settings)>4096:
                raise ValueError("Za duże ustawienia kontroli.")
            prefs=json.loads(preferences)
            cfg=json.loads(settings)
            if not isinstance(cfg,dict):
                raise ValueError("Nieprawidłowe ustawienia rozliczenia.")
            return await run_in_threadpool(state.map_completion,documentToken,revision,prefs,cfg)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/topology/audit")
    async def topology_audit(documentToken: str, revision: int,
                             limit: int = 600, code: str = "5310",
                             kind: str = "all", attributes: bool = False,
                             repeatedA1: bool = False):
        """Inspect native GEO-MAP P records without modifying the map."""
        try:
            return await run_in_threadpool(
                state.topology_audit, documentToken, revision, limit, code=code,
                kind=kind, attributes=attributes, repeated_a1=repeatedA1)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/viewport")
    async def viewport(xmin: float, ymin: float, xmax: float, ymax: float,
                       limit: int = MAX_RENDER_FEATURES, offset: int = 0,
                       native: bool = False):
        try:
            return state.viewport((xmin, ymin, xmax, ymax), limit, offset,
                                  native=native)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/select")
    async def select_by_attributes(code: str = "", a1: str = "",
                                   a2: str = "", match: str = "exact"):
        try:
            return state.select_by_attributes(
                code=code, a1=a1, a2=a2, match=match)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/find")
    async def find_objects(code: str = "", field: str = "*",
                           value: str = "", match: str = "contains",
                           limit: int = 120):
        try:
            return state.find_objects(
                code=code,field=field,value=value,match=match,limit=limit)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/edit/status")
    async def edit_status():
        return state.editing_status()

    async def edit_payload(request: Request, limit: int = 8 * 1024) -> dict:
        body = await receive(request, limit)
        try:
            payload = __import__("json").loads(body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Nieprawidłowe dane edycji JSON.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "Oczekiwano obiektu JSON.")
        return payload

    @app.post("/api/map/reproject")
    async def reproject_map(request: Request):
        payload = await edit_payload(request)
        try:
            copy = await run_in_threadpool(state.reprojected_copy, payload.get("source"),
                payload.get("target"), payload.get("documentToken"), payload.get("revision"))
            if registry is not None:
                return {"id": registry.create(copy)}
            from geostudio.coordinates import output_prj_text
            key = copy.editing_status()["documentToken"]
            if copy.editing_status()["hasReversibleMasks"]:
                name, raw, topology = copy.export_native_cutouts(key)
            else:
                name, raw = copy.export_positive_copy(key)
                topology = None
            output = BytesIO()
            with ZipFile(output, "w", compression=ZIP_STORED) as archive:
                archive.writestr(name, raw)
                archive.writestr(name[:-4]+".prj", output_prj_text(copy.map_epsg))
                visual = copy.export_visual_sidecar(raw)
                if visual:
                    archive.writestr(name[:-4]+".geostudio.json", visual)
                if topology:
                    archive.writestr(name[:-4]+".geostudio-topology.json", topology)
            return Response(output.getvalue(), media_type="application/zip")
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/crs/prj")
    async def underlay_read_prj(request: Request):
        """Verify an explicitly supplied WKT .prj; never guess CRS from X/Y."""
        if not state.metadata().get("loaded"):
            raise HTTPException(409,"Najpierw otwórz mapę MAP.")
        raw=await receive(request,MAX_PRJ)
        try:
            return {"epsg":verified_prj_epsg(raw)}
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/underlay/crs/point")
    async def underlay_transform_point(x: float, y: float,
                                        source: int, target: int):
        if not state.metadata().get("loaded"):
            raise HTTPException(409,"Najpierw otwórz mapę MAP.")
        try:
            return await run_in_threadpool(convert_point,x,y,source,target)
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/underlay/gcp")
    async def underlay_calibrate_gcp(request: Request):
        """Compute an affine image->MAP fit, without modifying MAP bytes."""
        data=await edit_payload(request,64 * 1024)
        try:
            return fit_gcp_payload(data.get("points"))
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    def raster_key(request):
        meta = state.metadata()
        if not meta.get("loaded") or request.headers.get("x-map-token") != meta.get("documentToken"):
            raise HTTPException(409, "Aktywna mapa uległa zmianie.")
        return meta["rasterMapKey"]

    @app.get("/api/underlay/raster/auto-calibrate/progress")
    async def auto_calibration_status(request: Request):
        raster_key(request)
        identity = state.comparison_identity()
        run = request.headers.get("x-calibration-run", "")
        digest = request.headers.get("x-raster-digest", "")
        with auto_progress_lock:
            if (not run or auto_progress.get("key") != (identity, digest, run)):
                return {"stage": "waiting"}
            return {"stage": auto_progress["stage"]}

    @app.post("/api/underlay/raster/auto-calibrate")
    async def auto_calibrate_raster(request: Request):
        """Read-only proposal, bound to the exact raster and working-map revision."""
        from shapely.errors import GEOSException
        map_key = raster_key(request)
        revision = request.headers.get("x-map-revision", "")
        try:
            digest = raster_digest(request.headers.get("x-raster-digest"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        identity = state.comparison_identity()
        if revision != str(identity[1]):
            raise HTTPException(409, "Mapa zmieniła się. Ponów kalibrację.")
        run = request.headers.get("x-calibration-run", "")
        if len(run) > 80:
            raise HTTPException(400, "Niepoprawny identyfikator kalibracji.")
        if not auto_calibration_lock.acquire(blocking=False):
            raise HTTPException(409, "Trwa automatyczna kalibracja innego rastra.")
        def progress(stage):
            with auto_progress_lock:
                auto_progress.update(key=(identity,digest,run),stage=stage)
        try:
            progress("upload")
            raw = await receive(request, MAX_RASTER_BYTES)
            if not raw:
                raw = await run_in_threadpool(raster_memory.raster_bytes, map_key, digest)
            if not raw:
                raise HTTPException(404, "Dodaj plik rastra ponownie.")
            if sha256(raw).hexdigest() != digest:
                raise HTTPException(400, "Plik nie odpowiada wybranemu rastrowi.")
            snapshot = state.comparison_snapshot("5216")
            if snapshot.identity != identity:
                raise HTTPException(409, "Mapa zmieniła się. Ponów kalibrację.")
            options = {"progress":progress}
            if request.headers.get("x-calibration-proposals") == "1":
                options["proposals"] = True
            result = await run_in_threadpool(auto_gcp_payload, raw, snapshot.objects, **options)
            if state.comparison_identity() != identity:
                raise HTTPException(409, "Mapa zmieniła się podczas kalibracji.")
            raster_key(request)
            return {**result, "digest": digest, "revision": snapshot.revision,
                    "documentToken": snapshot.token}
        except (ValueError, GEOSException) as exc:
            raise HTTPException(400, str(exc)) from exc
        except ImportError as exc:
            raise HTTPException(503, "Automatyczna kalibracja jest niedostępna. Użyj GCP ręcznie.") from exc
        finally:
            with auto_progress_lock:
                auto_progress.clear()
            auto_calibration_lock.release()

    @app.get("/api/underlay/calibrations")
    async def saved_rasters(request: Request):
        return await run_in_threadpool(raster_memory.placements, raster_key(request))

    @app.post("/api/underlay/calibrations")
    async def save_calibration(request: Request):
        key = raster_key(request)
        raw = await receive(request, MAX_RASTER_BYTES + 65536)
        length = int.from_bytes(raw[:4], "big")
        if not 0 < length <= 65532 or len(raw) < length + 4:
            raise HTTPException(400, "Nieprawidłowy zapis kalibracji.")
        try:
            settings = json.loads(raw[4:4+length])
            return await run_in_threadpool(raster_memory.remember, key, settings, raw[4+length:])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/underlay/calibrations/{digest}")
    async def restore_raster(digest: str, request: Request):
        raw = await run_in_threadpool(raster_memory.raster_bytes, raster_key(request), digest)
        if raw is None:
            raise HTTPException(404, "Brak zapisanego rastra.")
        image, meta = await run_in_threadpool(prepare_raster, raw)
        raster_a1_cache.remember(digest, image, meta)
        return Response(image, media_type="image/png", headers={
            "X-Raster-Source-Width": str(meta["sourceWidth"]),
            "X-Raster-Source-Height": str(meta["sourceHeight"])})

    @app.post("/api/underlay/raster/union")
    async def union_raster_pieces(request: Request):
        data = await edit_payload(request, 8 * 1024 * 1024)
        try:
            return await run_in_threadpool(raster_memory.merged_ring, data.get("rings"))
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/raster/prepare")
    async def underlay_prepare_tiff(request: Request):
        """Decode a raster into a bounded PNG preview without changing MAP."""
        if not state.metadata().get("loaded"):
            raise HTTPException(409,"Najpierw otwórz mapę MAP.")
        payload=await receive(request,MAX_RASTER_BYTES)
        try:
            image,meta=await run_in_threadpool(prepare_raster,payload)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        digest = sha256(payload).hexdigest()
        raster_a1_cache.remember(digest, image, meta)
        return Response(image,media_type="image/png",headers={
            "X-Raster-Digest":digest,
            "X-Raster-EPSG":str(meta["epsg"] or ""),
            "X-Raster-Affine":json.dumps(meta["coefficients"]),
            "X-Raster-Width":str(meta["width"]),
            "X-Raster-Height":str(meta["height"]),
            "X-Raster-Source-Width":str(meta["sourceWidth"]),
            "X-Raster-Source-Height":str(meta["sourceHeight"]),
        })

    @app.post("/api/underlay/raster/a1")
    async def recognize_raster_numbers(request: Request):
        # OCR uses the prepared image only. A1 coordinates stay in PNG pixels
        # and are independent of map revisions, calibrations and worker sizes.
        map_key = raster_key(request)
        data = await edit_payload(request, 4096)
        try:
            digest = raster_digest(data.get("digest"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        try:
            if not raster_a1_cache.contains(digest):
                def restore_preview():
                    raw = raster_memory.raster_bytes(map_key, digest)
                    return prepare_raster(raw) if raw is not None else None
                await run_in_threadpool(raster_a1_cache.restore, digest, restore_preview)
            result = await run_in_threadpool(raster_a1_cache.recognize, digest)
        except RasterPreviewMissing:
            # The frontend may re-upload its existing local File and retry
            # once only for this explicit code, never for a model failure or
            # the unrelated 404 returned when a document tab has been closed.
            return JSONResponse({"detail": "Dodaj raster ponownie, aby odczytać A1.",
                                 "code": "raster_preview_missing"}, status_code=404)
        except RasterOCRBusy as exc:
            return JSONResponse({"detail": str(exc), "code": "ocr_busy"},
                                status_code=503, headers={"Retry-After": "3"})
        except TimeoutError:
            return JSONResponse({"detail": "Odczyt A1 trwa zbyt długo. Numer możesz wpisać ręcznie.",
                                 "code": "ocr_timeout"}, status_code=504)
        except Exception:
            return JSONResponse({"detail": "Nie udało się odczytać A1 lokalnie. Numer możesz wpisać ręcznie.",
                                 "code": "ocr_unavailable"}, status_code=503)
        # Opening another MAP while the background job was running must not
        # deliver its result into a different document in the same tab.
        raster_key(request)
        return result

    @app.post("/api/replace/preview")
    async def replace_phrase_preview(request: Request):
        data=await edit_payload(request,256*1024)
        try:
            return state.preview_replace_phrase(
                data.get("operation"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/replace/apply")
    async def replace_phrase_apply(request: Request):
        data=await edit_payload(request,256*1024)
        try:
            return state.apply_replace_phrase(
                data.get("operation"),
                preview_key=data.get("previewKey"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/literowanie/preview")
    async def literowanie_preview(request: Request):
        payload=await edit_payload(request)
        try:
            return await run_in_threadpool(state.preview_literation,payload.get("tolerance"),
                document_token=payload.get("documentToken"),revision=payload.get("revision"),
                fallback_oddzial=payload.get("fallbackOddzial"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/literowanie/apply")
    async def literowanie_apply(request: Request):
        payload=await edit_payload(request)
        try:
            return await run_in_threadpool(state.apply_literation,payload.get("tolerance"),
                document_token=payload.get("documentToken"),revision=payload.get("revision"),
                preview_key=payload.get("previewKey"),fallback_oddzial=payload.get("fallbackOddzial"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/bulk/preview")
    async def bulk_preview(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.preview_bulk_fields(
                payload.get("ids"), payload.get("changes"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/bulk/apply")
    async def bulk_apply(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.apply_bulk_fields(
                payload.get("ids"), payload.get("changes"),
                preview_key=payload.get("previewKey"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/move/preview")
    async def move_preview(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.preview_move_polygons(
                payload.get("ids"), payload.get("dx"), payload.get("dy"),
                allow_detach=payload.get("allowDetach", False),
                snap_distance=payload.get("snapDistance", 0),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/move/apply")
    async def move_apply(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.apply_move_polygons(
                payload.get("ids"), payload.get("dx"), payload.get("dy"),
                allow_detach=payload.get("allowDetach", False),
                snap_distance=payload.get("snapDistance", 0),
                preview_key=payload.get("previewKey"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/raster/fit")
    async def fit_trace_outline(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.fit_trace_outline(payload.get("points"),
                document_token=payload.get("documentToken"), revision=payload.get("revision"),
                seed_points=payload.get("seedPoints", [payload["seedPoint"]] if "seedPoint" in payload else None),
                snap_distance=payload.get("snapDistance", 0), locked_points=payload.get("lockedPoints"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/raster/batch/fit")
    async def fit_trace_batch(request: Request):
        from .raster_trace_batch import MAX_BATCH_BODY_BYTES
        payload = await edit_payload(request, MAX_BATCH_BODY_BYTES)
        try:
            return await run_in_threadpool(state.fit_trace_batch, payload.get("items"),
                document_token=payload.get("documentToken"), revision=payload.get("revision"),
                snap_distance=payload.get("snapDistance", 0))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/raster/batch/preview")
    async def preview_trace_batch(request: Request):
        from .raster_trace_batch import MAX_BATCH_BODY_BYTES
        payload = await edit_payload(request, MAX_BATCH_BODY_BYTES)
        try:
            return await run_in_threadpool(state.preview_trace_batch, payload.get("items"),
                document_token=payload.get("documentToken"), revision=payload.get("revision"),
                without_a1=payload.get("withoutA1", False))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/underlay/raster/batch/apply")
    async def apply_trace_batch(request: Request):
        payload = await edit_payload(request)
        try:
            if "withoutA1" in payload:
                raise ValueError("Tryb zapisu A1 jest ustalany w podglądzie partii.")
            return await run_in_threadpool(state.apply_trace_batch,
                preview_key=payload.get("previewKey"), document_token=payload.get("documentToken"),
                revision=payload.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/digitize/boundary")
    async def digitize_boundary(request: Request):
        payload=await edit_payload(request,32*1024)
        try:
            return await run_in_threadpool(state.digitize_boundary,
                payload.get("start"),payload.get("end"),payload.get("candidateIds"),
                payload.get("tolerance"),payload.get("fromSketch"),
                document_token=payload.get("documentToken"),revision=payload.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/digitize/empty")
    async def digitize_empty(request: Request):
        payload=await edit_payload(request)
        try:
            return await run_in_threadpool(state.digitize_empty,payload.get("point"),
                payload.get("codes"),document_token=payload.get("documentToken"),
                revision=payload.get("revision"),previous_points=payload.get("previousPoints"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/settlement/small-divisions")
    async def small_divisions(documentToken: str, revision: int, minimum: int):
        try:
            return await run_in_threadpool(state.small_division_candidates, documentToken, revision, minimum)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/objects/preview")
    async def objects_preview(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.preview_object_operation(
                payload.get("operation"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/objects/apply")
    async def objects_apply(request: Request):
        payload = await edit_payload(request, 256 * 1024)
        try:
            return state.apply_object_operation(
                payload.get("operation"),
                preview_key=payload.get("previewKey"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/geometry/preview")
    async def geometry_preview(request: Request):
        payload=await edit_payload(request,256*1024)
        try:
            return state.preview_geometry_operation(
                payload.get("operation"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError,KeyError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/geometry/apply")
    async def geometry_apply(request: Request):
        payload=await edit_payload(request,256*1024)
        try:
            return state.apply_geometry_operation(
                payload.get("operation"),
                preview_key=payload.get("previewKey"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError,KeyError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.patch("/api/object/{fid}/code")
    async def update_line_code(fid: str, request: Request):
        payload = await edit_payload(request)
        try:
            return state.change_line_code(
                fid, payload.get("code"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/object/{fid}/fields")
    async def update_object_fields(fid: str, request: Request):
        payload = await edit_payload(request)
        try:
            return state.edit_fields(
                fid, payload.get("changes"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.patch("/api/object/{fid}/vertex")
    async def update_polygon_vertex(fid: str, request: Request):
        payload = await edit_payload(request, 32 * 1024)
        try:
            return state.move_vertex(
                fid, payload.get("index"), payload.get("x"), payload.get("y"),
                shared=payload.get("shared", False),
                snap_radius=payload.get("snapRadius", 0),follow=payload.get("follow"),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/clipboard/copy")
    async def clipboard_copy(request: Request):
        data=await edit_payload(request, 256*1024)
        try:
            return await run_in_threadpool(state.copy_map_objects,data.get("ids"),
                document_token=data.get("documentToken"),revision=data.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/clipboard/paste")
    async def clipboard_paste(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.paste_map_objects,data.get("clipboardKey"),
                data.get("x"),data.get("y"),
                document_token=data.get("documentToken"),revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/object/{fid}/vertices")
    async def insert_polygon_vertex(fid: str, request: Request):
        payload = await edit_payload(request)
        try:
            return state.insert_vertex(
                fid, payload.get("segmentIndex"),
                payload.get("x"), payload.get("y"),
                shared=payload.get("shared", False),
                edge_radius=payload.get("edgeRadius", 0),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/object/{fid}/vertices/{index}")
    async def remove_polygon_vertex(fid: str, index: int, request: Request):
        payload = await edit_payload(request)
        try:
            return state.delete_vertex(
                fid, index, shared=payload.get("shared", False),
                document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/compartments")
    async def get_compartment_areas(documentToken: str, revision: int):
        try:
            return await run_in_threadpool(state.compartment_areas,documentToken,revision)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compartments/export")
    async def prepare_compartment_export(request: Request):
        data = await edit_payload(request)
        try:
            return await run_in_threadpool(state.prepare_compartment_export,
                data.get("documentToken"), data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/compartments/export/download")
    async def download_compartment_export(documentToken: str, revision: int, ticket: str):
        try:
            name, content = await run_in_threadpool(
                state.download_compartment_export, documentToken, revision, ticket)
        except (RuntimeError, LookupError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(content, media_type="application/zip", headers={
            "Content-Disposition": "attachment; filename=" + name})

    @app.post("/api/compartments/name")
    async def rename_compartment(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.rename_compartment,
                data.get("areaId"),data.get("name"),
                document_token=data.get("documentToken"),revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compartments/literowanie")
    async def literate_compartment(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.literate_compartment,
                data.get("areaId"),data.get("number"),data.get("tolerance",1.0),
                document_token=data.get("documentToken"),revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compartments/a1/preview")
    async def preview_compartment_a1(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.preview_compartment_a1,
                data.get("areaId"),data.get("number"),data.get("preserveLetters"),
                document_token=data.get("documentToken"),revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compartments/a1/apply")
    async def apply_compartment_a1(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.apply_compartment_a1,
                data.get("previewKey"),document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compartments/number")
    async def add_compartment_number(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.add_compartment_number,
                data.get("areaId"),data.get("text"),document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/cartography/outline")
    async def get_outline_settings(code: str):
        try:
            return state.outline_settings(code)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/cartography/outline")
    async def set_outline_settings(request: Request):
        data=await edit_payload(request)
        try:
            return state.set_outline_settings(
                data.get("code"),data.get("stroke"),
                data.get("strokeWidth"),reset=data.get("reset",False),dash=data.get("dash"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/cartography/fills")
    async def get_fill_rules():
        return {"rules": state.fill_rules()}

    @app.post("/api/cartography/fills")
    async def set_fill_rules(request: Request):
        data = await edit_payload(request)
        try:
            return state.set_fill_rules_editable(
                data.get("rules"), document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/labels/settings")
    async def get_label_settings(code: str):
        try:
            return state.label_settings(code)
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/labels/move")
    async def move_label(request: Request):
        data=await edit_payload(request)
        try:
            return state.move_label(
                data.get("fid"),data.get("field"),data.get("x"),data.get("y"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/objects/dash")
    async def set_object_dash(request: Request):
        data=await edit_payload(request)
        try:
            return state.set_line_dash(
                data.get("uid"), data.get("dash"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/labels/auto-layout-5310")
    async def auto_layout_5310(request: Request):
        data=await edit_payload(request)
        try:
            return await run_in_threadpool(state.auto_layout_5310_labels,
                data.get("scope", "all"),
                data.get("scale", 5000),
                data.get("ids"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/labels/reset-leaders")
    async def reset_label_leaders(request: Request):
        data=await edit_payload(request)
        try:
            return state.reset_label_leaders(
                data.get("ids"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/select/code")
    async def select_by_code(request: Request):
        data=await request.json()
        try:
            return state.select_by_code(data.get("code"), data.get("bbox"),
                                        data.get("limit", 5000))
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/labels/leader")
    async def set_label_leader(request: Request):
        data=await edit_payload(request)
        try:
            return state.set_label_leader(
                data.get("fid"),data.get("slot"),data.get("enabled"),
                data.get("anchor"),data.get("preferLeft"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/labels/settings")
    async def set_label_settings(request: Request):
        data=await edit_payload(request)
        try:
            return state.set_label_settings(
                data.get("code"),data.get("field"),data.get("properties"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/sheet-items")
    async def set_sheet_items(request: Request):
        data=await edit_payload(request,512*1024)
        try:
            return state.set_sheet_items(
                data.get("items"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/compilation-scale")
    async def set_compilation_scale(request: Request):
        data=await edit_payload(request)
        try:
            return state.set_compilation_scale(
                data.get("denominator"),
                document_token=data.get("documentToken"),
                revision=data.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/edit/history")
    async def history_timeline(documentToken: str, revision: int):
        try:
            return await run_in_threadpool(state.history_timeline,
                document_token=documentToken,revision=revision)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/edit/history/jump")
    async def history_jump(request: Request):
        payload=await edit_payload(request)
        try:
            return await run_in_threadpool(state.jump_history,payload.get("stateId"),
                document_token=payload.get("documentToken"),revision=payload.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/edit/{direction}")
    async def history_action(direction: str, request: Request):
        payload = await edit_payload(request)
        try:
            return state.step_history(
                direction, document_token=payload.get("documentToken"),
                revision=payload.get("revision"),
            )
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/export/package")
    async def export_native_map_with_recovery(documentToken: str):
        """ZIP: MAP with required topology and optional visual label companion."""
        try:
            status=state.editing_status()
            if status["hasReversibleMasks"]:
                name,content,companion=state.export_native_cutouts(documentToken)
            else:
                name,content=state.export_positive_copy(documentToken)
                companion=state.export_topology_metadata(content)
            visual=state.export_visual_sidecar(content)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        stream=BytesIO()
        with ZipFile(stream,"w",compression=ZIP_STORED) as archive:
            archive.writestr(name,content)
            if state.map_epsg:
                from geostudio.coordinates import output_prj_text
                archive.writestr(name[:-4]+".prj", output_prj_text(state.map_epsg))
            if companion:
                archive.writestr(name[:-4]+".geostudio-topology.json",companion)
            if visual:
                archive.writestr(name[:-4]+".geostudio.json",visual)
        archive_name=name[:-4]+".zip"
        disposition=("attachment; filename=GeoStudio2_MAP_z_ustawieniami.zip; "
                     "filename*=UTF-8''"+quote(archive_name,safe=""))
        return Response(stream.getvalue(),media_type="application/zip",
                        headers={"Content-Disposition":disposition,
                                 "X-GeoStudio-Export":"map-topology-and-labels"})


    @app.post("/api/export/tiles/start")
    async def begin_large_raster_export(request: Request):
        """Start a temporary disk-backed ZIP, bound to this exact MAP revision."""
        try:
            data=json.loads(await receive(request,64*1024))
            if not isinstance(data,dict):
                raise ValueError("Nieprawidłowe opcje eksportu.")
            ticket=tiles.begin(
                data.get("documentToken"),data.get("revision"),
                data.get("filename"),data.get("format"),
                data.get("columns"),data.get("rows"),data.get("manifest",""))
            return {"ticket":ticket}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/export/tiles/{ticket}/part/{index}")
    async def add_large_raster_tile(ticket: str,index: int,request: Request):
        """One bounded browser-rendered tile, not a giant Canvas bitmap."""
        data=await receive(request,MAX_TILE_BYTES)
        try:
            tiles.add(ticket,index,data)
            return {"index":index,"stored":True}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/export/tiles/{ticket}/finish")
    async def finish_large_raster_export(ticket: str):
        try:
            return tiles.finish(ticket)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/export/tiles/{ticket}/download")
    async def download_large_raster_export(ticket: str):
        """Browser fallback; FileResponse streams the archive from disk."""
        try:
            filename,path=tiles.archive(ticket)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        return FileResponse(path,media_type="application/zip",
            filename=filename)

    @app.post("/api/export/mosaic/start")
    async def begin_single_tiff(request: Request):
        """Prepare one huge TIFF file without using a huge browser canvas."""
        try:
            data=json.loads(await receive(request,64*1024))
            if not isinstance(data,dict):
                raise ValueError("Nieprawidłowe parametry TIFF.")
            ticket=tiles.begin_mosaic(
                data.get("documentToken"),data.get("revision"),
                data.get("filename"),data.get("width"),data.get("height"),
                data.get("dpi"),data.get("tileWidth"),data.get("tileHeight"),data.get("format","tiff"))
            return {"ticket":ticket}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/export/mosaic/{ticket}/part/{index}")
    async def add_single_tiff_part(ticket: str, index: int, request: Request):
        try:
            data=await receive(request,MAX_TILE_BYTES)
            await run_in_threadpool(tiles.add_mosaic,
                                    ticket,index,data)
            return {"index":index,"stored":True}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/export/mosaic/{ticket}/finish")
    async def complete_single_tiff(ticket: str):
        try:
            return await run_in_threadpool(tiles.finish_mosaic,ticket)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/export/mosaic/{ticket}/download")
    async def download_single_tiff(ticket: str):
        """Stream a single TIFF/BigTIFF file from temporary disk."""
        try:
            filename,path=tiles.archive(ticket)
            if not filename.endswith((".tif",".jpg",".png")):
                raise ValueError("Wybrany eksport nie jest obrazem TIFF.")
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        return FileResponse(path,media_type={".jpg":"image/jpeg",".png":"image/png",".tif":"image/tiff"}[path.suffix],filename=filename)

    @app.post("/api/export/buffer")
    async def save_generated_export_buffer(request: Request):
        try:
            data=await receive(request,120*1024*1024)
            name=unquote(request.headers.get("x-export-name",""))
            extension=request.headers.get("x-export-format","").lower()
            document_token=request.headers.get("x-document-token","")
            revision=int(request.headers.get("x-document-revision","-1"))
            ticket=state.store_generated_export(
                document_token,revision,name,extension,data)
            return {"ticket":ticket}
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/export/pdf")
    async def download_vector_pdf(request: Request):
        """True vector A0-A4 PDF; user-authored legend/frame/table in JSON."""
        raw=await receive(request,2*1024*1024)
        try:
            payload=json.loads(raw)
            if not isinstance(payload,dict):
                raise ValueError("Nieprawidłowe parametry PDF.")
            filename,pdf=await run_in_threadpool(
                state.export_vector_pdf,payload.get("documentToken"),
                payload.get("options"))
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc
        return Response(pdf,media_type="application/pdf",
            headers={"Content-Disposition":("attachment; filename=GeoStudio2_arkusz.pdf; "+
                "filename*=UTF-8''"+quote(filename,safe=""))})

    @app.post("/api/val/preview")
    async def preview_val(request: Request):
        try:
            payload = await request.json()
            if not isinstance(payload, dict) or set(payload) != {"documentToken", "revision"}:
                raise ValueError("Nieprawidłowe parametry VAL.")
            return await run_in_threadpool(state.preview_val, payload.get("documentToken"),
                                          payload.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/settlement/inventory")
    async def import_parcel_inventory(request: Request, documentToken: str,
                                      revision: int, unit: str="m2", filename: str="Ewidencja.xlsx"):
        from .reconciliation import MAX_INVENTORY_BYTES
        try:
            if len(filename)>255 or not filename.lower().endswith((".xls",".xlsx")):
                raise ValueError("Wybierz plik ewidencji .xls lub .xlsx.")
            raw=await receive(request,MAX_INVENTORY_BYTES)
            return await run_in_threadpool(state.import_parcel_inventory,
                                           documentToken,revision,raw,unit,filename)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.delete("/api/settlement/inventory")
    async def clear_parcel_inventory(documentToken: str, revision: int):
        try:
            return await run_in_threadpool(state.clear_parcel_inventory,documentToken,revision)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/settlement/inventory/parcel/{fid}")
    async def parcel_inventory_details(fid: str, documentToken: str, revision: int):
        try:
            return await run_in_threadpool(state.parcel_inventory_details,
                                           fid,documentToken,revision)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/settlement/reconcile")
    async def reconcile_inventory(request: Request, documentToken: str, revision: int,
                                  source: str, unit: str="m2", settings: str="{}", filename: str=""):
        from .reconciliation import MAX_INVENTORY_BYTES
        import json
        try:
            if len(filename)>255 or (filename and not filename.lower().endswith((".xls",".xlsx"))):
                raise ValueError("Wybierz plik ewidencji .xls lub .xlsx.")
            if len(settings)>4096:
                raise ValueError("Za duże ustawienia rozliczenia.")
            cfg=json.loads(settings)
            raw=await receive(request,MAX_INVENTORY_BYTES)
            return await run_in_threadpool(state.reconcile_inventory,documentToken,
                                           revision,raw,source,unit,cfg,filename)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/settlement/equalize")
    async def equalize_parcel_balance(request: Request):
        try:
            payload=json.loads(await receive(request,4096))
            if (not isinstance(payload,dict) or set(payload)!={"documentToken","revision","reportId","fid"}
                    or not isinstance(payload["fid"],str) or not isinstance(payload["reportId"],str)):
                raise ValueError("Nieprawidłowe parametry wyrównania.")
            return await run_in_threadpool(state.equalize_parcel_balance,payload["documentToken"],
                payload["revision"],payload["reportId"],payload["fid"])
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/settlement/reconciled/prepare")
    async def prepare_reconciled(request: Request):
        import json
        try:
            payload=json.loads(await receive(request,8192))
            if not isinstance(payload,dict) or set(payload)!={"documentToken","revision","reportId","partial"}:
                raise ValueError("Nieprawidłowe parametry rozliczenia.")
            return await run_in_threadpool(state.prepare_reconciled,payload["documentToken"],
                payload["revision"],payload["reportId"],payload["partial"])
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.post("/api/settlement/excel/prepare")
    async def prepare_excel(request: Request):
        try:
            payload = await request.json()
            if not isinstance(payload, dict) or set(payload) != {"documentToken", "revision"}:
                raise ValueError("Nieprawidłowe parametry rozliczenia Excel.")
            return await run_in_threadpool(state.prepare_excel, payload.get("documentToken"),
                                          payload.get("revision"))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/settlement/excel/download")
    async def download_excel(documentToken: str, revision: int, ticket: str):
        try:
            name, content = await run_in_threadpool(state.download_excel, documentToken, revision, ticket)
        except (RuntimeError, LookupError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename=GeoStudio.xlsx; filename*=UTF-8''" + quote(name, safe="")})

    @app.get("/api/val/download")
    async def download_val(documentToken: str, revision: int, ticket: str):
        try:
            name, content = await run_in_threadpool(state.download_val, documentToken, revision, ticket)
        except (RuntimeError, LookupError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename=GeoStudio.VAL; filename*=UTF-8''" + quote(name, safe=""),
        })

    @app.get("/api/export/shp")
    async def download_shp(documentToken: str, revision: int, bounds: str | None = None,
                           epsg: int | None = None):
        try:
            region=json.loads(bounds) if bounds is not None else None
            name, content=await run_in_threadpool(state.export_shp,documentToken,revision,region,epsg)
        except RuntimeError as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ValueError,TypeError) as exc:
            raise HTTPException(400,str(exc)) from exc
        return Response(content,media_type="application/zip",headers={
            "Content-Disposition":("attachment; filename=GeoStudio2_SHP.zip; "+
                "filename*=UTF-8\x27\x27"+quote(name,safe=""))})

    @app.get("/api/export/dxf")
    async def download_dxf(documentToken: str, bounds: str | None = None):
        try:
            region=json.loads(bounds) if bounds is not None else None
            name, content = state.export_dxf(documentToken, bounds=region)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        disposition = ("attachment; filename=GeoStudio2_eksport.dxf; "
                       "filename*=UTF-8''" + quote(name, safe=""))
        return Response(content, media_type="application/dxf",
                        headers={"Content-Disposition": disposition})

    @app.get("/api/export/map")
    async def download_map_copy(documentToken: str, normalizePositive: bool = False):
        try:
            filename, content = (state.export_positive_copy(documentToken)
                if normalizePositive else state.export_copy(documentToken))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        # Safe fixed ASCII fallback plus RFC5987 encoding for Polish letters.
        disposition = ("attachment; filename=GeoStudio2_kopia.MAP; "
                       "filename*=UTF-8''" + quote(filename, safe=""))
        return Response(
            content, media_type="application/octet-stream",
            headers={"Content-Disposition": disposition,
                     "X-Map-Checksum": "regenerated"},
        )

    @app.get("/api/object/{fid}")
    async def details(fid: str):
        try:
            return await run_in_threadpool(state.details, fid)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    return app
