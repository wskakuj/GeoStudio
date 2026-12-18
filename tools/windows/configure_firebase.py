"""Write the temporary client configuration for a Windows preview build.

The PowerShell builder restores the tracked template in a finally block.
Never log the key, accept executable text, or load a service account file.
"""
from pathlib import Path
import os
import argparse

from geostudio.web_app.firebase_auth import AuthError, FirebaseConfig, require_full_config
from geostudio.web_app.update_manifest import public_key


def render_config(project_id, api_key, offline_url="", offline_public_key="", admin_url="", *,
                  require_full=False, update_public_key="", require_updates=False, share_url=""):
    config = FirebaseConfig(project_id.strip(), api_key.strip(),
                            offline_url.strip(), offline_public_key.strip(), admin_url.strip())
    if require_full:
        require_full_config(config)
    update_public_key = update_public_key.strip()
    if require_updates and not update_public_key:
        raise AuthError("Brakuje klucza publicznego aktualizatora.")
    if update_public_key:
        try:
            public_key(update_public_key)
        except ValueError:
            raise AuthError("Nieprawidłowy klucz publiczny aktualizatora.") from None
    share_url = share_url.strip()
    if share_url:
        from urllib.parse import urlsplit
        target = urlsplit(share_url)
        if (target.scheme != "https" or not target.hostname
                or not target.hostname.endswith(".workers.dev")
                or target.hostname == "workers.dev"
                or target.username or target.password or target.query or target.fragment
                or target.port not in (None, 443) or target.path not in ("", "/")):
            raise AuthError("Nieprawidłowy adres GeoStudio Share.")
    return ("# Generated for this build only. Do not commit.\n"
            f"PROJECT_ID = {config.project_id!r}\n"
            f"WEB_API_KEY = {config.api_key!r}\n"
            f"OFFLINE_URL = {config.offline_url!r}\n"
            f"OFFLINE_PUBLIC_KEY = {config.offline_public_key!r}\n"
            f"ADMIN_URL = {config.admin_url!r}\n"
            f"SHARE_URL = {share_url!r}\n"
            f"UPDATE_PUBLIC_KEY = {update_public_key!r}\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-full", action="store_true")
    parser.add_argument("--require-updates", action="store_true")
    args = parser.parse_args()
    try:
        text = render_config(os.environ.get("GEOSTUDIO_FIREBASE_PROJECT_ID", ""),
                             os.environ.get("GEOSTUDIO_FIREBASE_WEB_API_KEY", ""),
                             os.environ.get("GEOSTUDIO_OFFLINE_URL", ""),
                             os.environ.get("GEOSTUDIO_OFFLINE_PUBLIC_KEY", ""),
                             os.environ.get("GEOSTUDIO_ADMIN_URL", ""),
                             require_full=args.require_full,
                             update_public_key=os.environ.get("GEOSTUDIO_UPDATE_PUBLIC_KEY", ""),
                             require_updates=args.require_updates,
                             share_url=os.environ.get("GEOSTUDIO_SHARE_URL", ""))
    except AuthError:
        return 1
    target = Path(__file__).resolve().parents[2] / "geostudio/web_app/firebase_settings.py"
    target.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
