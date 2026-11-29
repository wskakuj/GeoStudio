"""Sign an already tested release installer in the manual release workflow."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from geostudio.web_app.update_manifest import MANIFEST_NAME, create_manifest, installer_name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    try:
        private = os.environ.get("GEOSTUDIO_UPDATE_SIGNING_KEY", "").strip()
        public = os.environ.get("GEOSTUDIO_UPDATE_PUBLIC_KEY", "").strip()
        installer = args.directory / installer_name(args.version)
        signed = create_manifest(installer, args.version, private, public)
        with (args.directory / MANIFEST_NAME).open("xb") as out:
            out.write(signed)
    except (ValueError, OSError):
        # Never echo keys or environment values, even on failure.
        parser.exit(1, "Update signing failed: check the matching key pair and installer.\n")
    print("Signed release manifest created and verified.")


if __name__ == "__main__":
    main()
