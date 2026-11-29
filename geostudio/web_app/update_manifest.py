"""Sign and verify a strictly scoped authenticated Windows release manifest."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
from cryptography.exceptions import InvalidSignature

REPOSITORY = "wskakuj/GeoStudio"
CHANNEL = "authenticated-windows-x64"
MIN_VERSION = (2, 0, 110)
MANIFEST_NAME = "GeoStudio2-update.json"
MAX_INSTALLER_SIZE = 1024 * 1024 * 1024
MAX_MANIFEST_SIZE = 8192
FIELDS = {"schema", "repository", "channel", "version", "asset", "size", "sha256"}


def encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode(value: str, size: int) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid update key or signature.")
    if len(value) != (size * 8 + 5) // 6:
        raise ValueError("Invalid update key or signature.")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if len(raw) != size or encode(raw) != value:
        raise ValueError("Invalid update key or signature.")
    return raw


def version_tuple(version: str) -> tuple[int, int, int]:
    if not isinstance(version, str) or not re.fullmatch(
            r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})", version):
        raise ValueError("Invalid update version.")
    return tuple(map(int, version.split(".")))


def installer_name(version: str) -> str:
    version_tuple(version)
    return f"GeoStudio2-Setup-{version}-x64.exe"


def release_url(version: str, name: str) -> str:
    if name not in (installer_name(version), MANIFEST_NAME):
        raise ValueError("Invalid release asset.")
    return f"https://github.com/{REPOSITORY}/releases/download/v{version}/{name}"


def public_key(value: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(decode(value, 32))


def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def validate_payload(payload: dict) -> dict:
    if not isinstance(payload, dict) or set(payload) != FIELDS:
        raise ValueError("Invalid update manifest.")
    if (type(payload["schema"]) is not int or payload["schema"] != 1
            or payload["repository"] != REPOSITORY or payload["channel"] != CHANNEL):
        raise ValueError("Invalid update channel.")
    version = payload["version"]
    if version_tuple(version) < MIN_VERSION or payload["asset"] != installer_name(version):
        raise ValueError("Invalid update version or asset.")
    if (type(payload["size"]) is not int or not 1 <= payload["size"] <= MAX_INSTALLER_SIZE
            or not isinstance(payload["sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", payload["sha256"])):
        raise ValueError("Invalid installer checksum or size.")
    return payload


def file_digest(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_INSTALLER_SIZE:
                raise ValueError("Installer is too large.")
            digest.update(chunk)
    return size, digest.hexdigest()


def create_manifest(path: Path, version: str, private_value: str, public_value: str) -> bytes:
    private = Ed25519PrivateKey.from_private_bytes(decode(private_value, 32))
    actual_public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    if actual_public != decode(public_value, 32):
        raise ValueError("Update signing key does not match the configured public key.")
    if path.name != installer_name(version):
        raise ValueError("Installer filename does not match release version.")
    size, digest = file_digest(path)
    payload = validate_payload({
        "schema": 1, "repository": REPOSITORY, "channel": CHANNEL,
        "version": version, "asset": path.name, "size": size, "sha256": digest,
    })
    envelope = {"payload": payload, "signature": encode(private.sign(canonical(payload)))}
    result = canonical(envelope)
    verify_manifest(result, public_value)
    return result


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest field.")
        result[key] = value
    return result


def verify_manifest(raw: bytes, public_value: str) -> dict:
    if not isinstance(raw, bytes) or len(raw) > MAX_MANIFEST_SIZE:
        raise ValueError("Invalid manifest size.")
    try:
        envelope = json.loads(raw, object_pairs_hook=_unique_pairs)
        if not isinstance(envelope, dict) or set(envelope) != {"payload", "signature"}:
            raise ValueError("Invalid manifest envelope.")
        payload = validate_payload(envelope["payload"])
        public_key(public_value).verify(decode(envelope["signature"], 64), canonical(payload))
        return payload
    except (InvalidSignature, TypeError, UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError("Update manifest signature or content is invalid.") from exc
