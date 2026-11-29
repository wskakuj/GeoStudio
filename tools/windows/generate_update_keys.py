"""Run locally, once. Never send the private output to chat or commit it."""
from __future__ import annotations

import argparse
import base64
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = args.directory.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    secret_file = directory / "update-private.txt"
    public_file = directory / "update-public.txt"
    if secret_file.exists() or public_file.exists():
        parser.exit(1, "Keys already exist. Do not overwrite the release signing key.\n")
    private = Ed25519PrivateKey.generate()
    secret = encode(private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption()))
    public = encode(private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    # Exclusive creation prevents accidental replacement.
    with secret_file.open("x", encoding="ascii") as out:
        out.write(secret)
    with public_file.open("x", encoding="ascii") as out:
        out.write(public)
    print("Created local files: update-private.txt and update-public.txt.")
    print("Keep a secure backup of the private key; never commit either key file.")


if __name__ == "__main__":
    main()
