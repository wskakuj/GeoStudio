"""No production keys, network or installer execution in these unit tests."""
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from geostudio.web_app import secure_update as u
from geostudio.web_app import update_manifest as m


@pytest.fixture
def signed(tmp_path):
    key = Ed25519PrivateKey.generate()
    private = m.encode(key.private_bytes(serialization.Encoding.Raw,
                                       serialization.PrivateFormat.Raw,
                                       serialization.NoEncryption()))
    public = m.encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                   serialization.PublicFormat.Raw))
    installer = tmp_path / m.installer_name("2.0.111")
    installer.write_bytes(b"synthetic installer bytes")
    raw = m.create_manifest(installer, "2.0.111", private, public)
    payload = m.verify_manifest(raw, public)
    return SimpleNamespace(private=private, public=public, installer=installer, raw=raw, payload=payload)


def fake_release(signed):
    v = signed.payload["version"]
    return {"tag_name": "v" + v, "draft": False, "prerelease": False, "assets": [
        {"name": m.MANIFEST_NAME, "browser_download_url": m.release_url(v, m.MANIFEST_NAME)},
        {"name": signed.payload["asset"], "browser_download_url": m.release_url(v, signed.payload["asset"]),
         "size": signed.payload["size"]},
    ]}


def mock_release(monkeypatch, signed, release):
    def read(url, limit):
        if url == u.API_LATEST:
            return json.dumps(release).encode()
        assert url == m.release_url(signed.payload["version"], m.MANIFEST_NAME)
        return signed.raw
    monkeypatch.setattr(u, "_read", read)


def test_manifest_verifies_and_rejects_modified_fields(signed):
    assert signed.payload["channel"] == m.CHANNEL
    for field, value in (("sha256", "0"*64), ("size", 123), ("version", "2.0.112"),
                         ("repository", "other/repo"), ("channel", "unsigned"),
                         ("asset", "other.exe")):
        envelope = json.loads(signed.raw)
        envelope["payload"][field] = value
        with pytest.raises(ValueError):
            m.verify_manifest(json.dumps(envelope).encode(), signed.public)
    other = m.encode(Ed25519PrivateKey.generate().public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    with pytest.raises(ValueError):
        m.verify_manifest(signed.raw, other)
    with pytest.raises(ValueError):
        m.create_manifest(signed.installer, "2.0.111", signed.private, other)


def test_only_newer_matching_signed_releases(monkeypatch, signed):
    release = fake_release(signed)
    mock_release(monkeypatch, signed, release)
    info = u.check(current="2.0.110", key=signed.public)
    assert info["version"] == "2.0.111"
    assert u.check(current="2.0.111", key=signed.public) is None
    assert u.check(current="2.0.112", key=signed.public) is None
    release["prerelease"] = True
    mock_release(monkeypatch, signed, release)
    assert u.check(current="2.0.110", key=signed.public) is None


@pytest.mark.parametrize("failure", ["unsigned", "wrong_url", "wrong_size", "wrong_tag", "tampered"])
def test_invalid_release_is_not_offered(monkeypatch, signed, failure):
    release = fake_release(signed)
    if failure == "unsigned":
        release["assets"] = release["assets"][1:]
    elif failure == "wrong_url":
        release["assets"][1]["browser_download_url"] = "https://evil.invalid/installer.exe"
    elif failure == "wrong_size":
        release["assets"][1]["size"] += 1
    elif failure == "wrong_tag":
        release["tag_name"] = "v2.0.112"
        release["assets"][0]["browser_download_url"] = m.release_url("2.0.112", m.MANIFEST_NAME)
        monkeypatch.setattr(u, "_read", lambda url, limit: json.dumps(release).encode()
                            if url == u.API_LATEST else signed.raw)
        with pytest.raises(u.UpdateError):
            u.check(current="2.0.110", key=signed.public)
        return
    else:
        signed.raw = signed.raw.replace(b"authenticated-windows-x64", b"untrusted")
    mock_release(monkeypatch, signed, release)
    with pytest.raises(u.UpdateError):
        u.check(current="2.0.110", key=signed.public)


def test_verified_download_ignores_untrusted_metadata_and_checks_all_bytes(monkeypatch, signed, tmp_path):
    expected = m.release_url("2.0.111", signed.payload["asset"])
    info = {"manifest": signed.raw, "assetUrl": "https://untrusted.invalid/evil.exe"}
    raw = signed.installer.read_bytes()

    def open_good(url, timeout):
        assert url == expected
        return io.BytesIO(raw)

    target = tmp_path / "verified"
    target.mkdir()
    monkeypatch.setattr(u, "_open", open_good)
    assert u.download_verified(info, target, key=signed.public, current="2.0.110").read_bytes() == raw
    for i, bad in enumerate((raw[:-1], raw + b"x", b"x"*len(raw))):
        folder = tmp_path / str(i)
        folder.mkdir()
        monkeypatch.setattr(u, "_open", lambda *a, **k: io.BytesIO(bad))
        with pytest.raises(u.UpdateError):
            u.download_verified(info, folder, key=signed.public, current="2.0.110")
    with pytest.raises(u.UpdateError):
        u.download_verified(info, target, key=signed.public, current="2.0.111")


def test_installation_script_never_downloads_or_kills():
    code = u.installation_script(Path("C:/tmp/setup.exe"), Path("D:/GeoStudio/GeoStudio2.exe"), "0"*64, 10)
    assert "Get-FileHash" in code and "SHA256" in code
    assert "Get-Process -Name GeoStudio2" in code
    assert "/NOCLOSEAPPLICATIONS" in code and "/NORESTART" in code
    assert "Stop-Process" not in code and "taskkill" not in code
    assert "Invoke-WebRequest" not in code and "HttpWebRequest" not in code
    assert code.index("Get-FileHash") < code.index("Start-Process -FilePath $target")


def test_redirect_policy():
    assert u._trusted_url("https://release-assets.githubusercontent.com/path?token=x")
    for url in ("http://github.com/x", "https://github.com.evil.invalid/x",
                "https://github.com:444/x", "https://user@github.com/x", "file:///x"):
        assert not u._trusted_url(url)


def test_bridge_blocks_dirty_maps_and_unapproved_update(monkeypatch):
    from geostudio.web_app.documents import DocumentNativeBridge, DocumentRegistry
    registry = DocumentRegistry()
    workspace = registry.get(registry.initial_id).workspace
    monkeypatch.setattr(workspace, "editing_status", lambda: {"dirty": True})
    gate = SimpleNamespace(status=lambda: {"active": True})
    bridge = DocumentNativeBridge(registry, gate, close_window=lambda: pytest.fail("Must not close"))
    monkeypatch.setattr(u, "installed_executable", lambda: Path("GeoStudio2.exe"))
    monkeypatch.setattr(u, "check", lambda: {"version": "2.0.111", "size": 20})
    monkeypatch.setattr(u, "prepare_update", lambda *a, **kw: pytest.fail("Must not stage"))
    assert bridge.check_update()["available"]
    assert not bridge.install_update("2.0.111")["started"]
    workspace.editing_status = lambda: {"dirty": False}
    assert not bridge.install_update("2.0.112")["started"]
    assert not bridge.install_update()["started"]
    gate.status = lambda: {"active": False}
    assert not bridge.check_update()["available"]
    assert not bridge.install_update("2.0.111")["started"]
    assert not DocumentNativeBridge(registry, None).check_update()["available"]


def test_schedule_rechecks_maps_after_download(monkeypatch, signed, tmp_path):
    exe = Path("GeoStudio2.exe")
    monkeypatch.setattr(u, "available_on_platform", lambda: True)
    monkeypatch.setattr(u, "installed_executable", lambda: exe)
    monkeypatch.setattr(u, "configured_key", lambda: signed.public)
    directory = tmp_path / "staging"
    directory.mkdir()
    monkeypatch.setattr(u.tempfile, "mkdtemp", lambda **kw: str(directory))
    monkeypatch.setattr(u, "download_verified", lambda info, path: signed.installer)
    checks = iter((True, False))
    monkeypatch.setattr(u.subprocess, "Popen", lambda *a, **kw: pytest.fail("Must not start"))
    with pytest.raises(u.UpdateError):
        u.schedule({"manifest": signed.raw}, exe, lambda: next(checks))
    assert not directory.exists()



def test_download_progress_is_actual_signed_byte_count(monkeypatch, signed, tmp_path):
    data = signed.installer.read_bytes()
    class SmallChunks(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(5, size))
    monkeypatch.setattr(u, "_open", lambda *a, **k: SmallChunks(data))
    directory = tmp_path / "progress"
    directory.mkdir()
    events = []
    result = u.download_verified({"manifest": signed.raw}, directory, key=signed.public,
                                 current="2.0.110", progress=lambda *args: events.append(args))
    assert result.read_bytes() == data
    assert events[0] == ("downloading", 0, len(data))
    assert events[-1] == ("verifying", len(data), len(data))
    assert all(total == len(data) for _, _, total in events)
    assert [received for _, received, _ in events] == sorted(received for _, received, _ in events)
    assert any(0 < received < len(data) for _, received, _ in events)


def test_automatic_check_runs_once_and_manual_check_remains_available(monkeypatch):
    from geostudio.web_app.documents import DocumentNativeBridge, DocumentRegistry
    gate = SimpleNamespace(status=lambda: {"active": True})
    calls = []
    monkeypatch.setattr(u, "installed_executable", lambda: Path("GeoStudio2.exe"))
    def check():
        calls.append(True)
        return {"version": "9.0.0", "size": 42}
    monkeypatch.setattr(u, "check", check)
    bridge = DocumentNativeBridge(DocumentRegistry(), gate)
    assert bridge.check_update(True)["size"] == 42
    assert bridge.check_update(True)["available"] is False
    assert calls == [True]
    assert bridge.check_update(False)["available"] is True
    assert calls == [True, True]
    disabled = DocumentNativeBridge(DocumentRegistry(), gate, auto_check=False)
    assert not disabled.check_update(True)["available"]
    assert calls == [True, True]


@pytest.fixture
def update_bridge(monkeypatch, signed, tmp_path):
    from geostudio.web_app.documents import DocumentNativeBridge, DocumentRegistry
    registry = DocumentRegistry()
    exe = Path("GeoStudio2.exe")
    gate = SimpleNamespace(status=lambda: {"active": True},
                           allows_native=lambda operation: True,
                           allows_http=lambda method, path: True)
    close_calls = []
    bridge = DocumentNativeBridge(registry, gate, close_window=lambda: close_calls.append(True) or True)
    monkeypatch.setattr(u, "available_on_platform", lambda: True)
    monkeypatch.setattr(u, "installed_executable", lambda: exe)
    monkeypatch.setattr(u, "configured_key", lambda: signed.public)
    monkeypatch.setattr(u.updater, "current_version", lambda: "2.0.110")
    monkeypatch.setattr(u, "check", lambda: {"version": "2.0.111", "size": signed.payload["size"],
                                            "manifest": signed.raw})
    stage = tmp_path / "new-staging"
    def mkdtemp(**kwargs):
        stage.mkdir()
        return str(stage)
    # Scope the fake to the updater; other document tabs own real TemporaryDirectory stores.
    monkeypatch.setattr(u, "tempfile", SimpleNamespace(mkdtemp=mkdtemp))
    monkeypatch.setattr(u, "_open", lambda *a, **k: io.BytesIO(signed.installer.read_bytes()))
    monkeypatch.setattr(u.subprocess, "Popen", lambda *a, **k: pytest.fail("Do not start a helper in the editor"))
    return SimpleNamespace(bridge=bridge, registry=registry, gate=gate, close_calls=close_calls, stage=stage)


def test_staging_freezes_all_mutations_and_closes_only_after_verified_consent(update_bridge):
    t = update_bridge
    t.registry.create()
    result = t.bridge.install_update("2.0.111")
    assert result == {"started": True, "version": "2.0.111"}
    assert t.bridge.update_progress()["phase"] == "ready"
    assert t.bridge.update_progress()["received"] == t.bridge.update_progress()["total"]
    assert t.close_calls == [] and t.stage.is_dir()
    assert not t.bridge._allow_window_close()
    assert not t.registry.begin_operation()
    with pytest.raises(ValueError, match="aktualizacja"):
        t.registry.create()
    with pytest.raises(RuntimeError, match="aktualizacja"):
        t.bridge.document_call(t.registry.initial_id, "open_map", [])
    assert not t.bridge.finish_update("2.0.112")["closing"]
    assert t.bridge._take_prepared_update() is None
    assert t.bridge.finish_update("2.0.111") == {"closing": True}
    assert t.close_calls == [True]
    assert t.bridge._allow_window_close()
    prepared = t.bridge._take_prepared_update()
    assert prepared.version == "2.0.111"
    assert prepared.target.is_file()
    assert t.bridge._take_prepared_update() is None
    u.discard_prepared(prepared)
    assert not t.stage.exists()


def test_staging_refuses_busy_or_dirty_second_map(update_bridge, monkeypatch):
    t = update_bridge
    second = t.registry.create()
    assert t.registry.begin_operation()
    try:
        assert not t.bridge.install_update("2.0.111")["started"]
    finally:
        t.registry.end_operation()
    assert t.bridge._allow_window_close()
    monkeypatch.setattr(t.registry.get(second).workspace, "editing_status", lambda: {"dirty": True})
    assert not t.bridge.install_update("2.0.111")["started"]
    assert t.close_calls == [] and not t.stage.exists()


def test_cancel_before_or_after_download_releases_registry(update_bridge, monkeypatch, signed):
    t = update_bridge
    raw = signed.installer.read_bytes()
    class Cancelling(io.BytesIO):
        def read(self, size=-1):
            assert t.bridge.cancel_update()["cancelled"]
            return super().read(size)
    monkeypatch.setattr(u, "_open", lambda *a, **k: Cancelling(raw))
    result = t.bridge.install_update("2.0.111")
    assert not result["started"] and "Anulowano" in result["reason"]
    assert not t.stage.exists()
    assert t.registry.begin_operation()
    t.registry.end_operation()
    monkeypatch.setattr(u, "_open", lambda *a, **k: io.BytesIO(raw))
    assert t.bridge.install_update("2.0.111")["started"]
    assert t.bridge.cancel_update() == {"cancelled": True}
    assert not t.stage.exists()
    assert t.registry.begin_operation()
    t.registry.end_operation()
    assert not t.bridge.finish_update("2.0.111")["closing"]
    assert t.close_calls == []


@pytest.mark.parametrize("fail", ["bad_bytes", "access", "close"])
def test_failed_update_keeps_editor_available(update_bridge, monkeypatch, fail):
    t = update_bridge
    if fail == "bad_bytes":
        monkeypatch.setattr(u, "_open", lambda *a, **k: io.BytesIO(b"wrong bytes"))
        assert not t.bridge.install_update("2.0.111")["started"]
    else:
        assert t.bridge.install_update("2.0.111")["started"]
        if fail == "access":
            t.gate.status = lambda: {"active": False}
        else:
            t.bridge._close_window = lambda: False
        assert not t.bridge.finish_update("2.0.111")["closing"]
    assert t.bridge._take_prepared_update() is None
    assert t.bridge._allow_window_close()
    assert not t.stage.exists()
    assert t.registry.begin_operation()
    t.registry.end_operation()


def test_update_reservation_blocks_http_writes_but_not_status():
    from fastapi.testclient import TestClient
    from geostudio.web_app.server import create_app
    app = create_app(multi_document=True)
    registry = app.state.documents
    auth = {"X-GeoStudio-Token": app.state.api_token,
            "X-GeoStudio-Document": registry.initial_id}
    with TestClient(app) as client:
        assert registry.freeze_for_update()
        assert client.get("/api/edit/status", headers=auth).status_code == 200
        assert client.post("/api/documents", headers=auth).status_code == 409
        assert client.post("/api/map", headers=auth, content=b"data").status_code == 409
        assert client.post("/auth/logout", headers=auth).status_code == 409
        registry.unfreeze_update()
        assert client.post("/api/documents", headers=auth).status_code == 201
