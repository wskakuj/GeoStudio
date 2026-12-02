"""Exercise the actual cursor editor/menu helpers against a deterministic DOM."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_quick_map_actions():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [node, str(Path(__file__).with_suffix(".cjs"))],
        cwd=root, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
