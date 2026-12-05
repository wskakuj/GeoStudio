"""Inspector navigation and simplified reconciliation controls."""
from pathlib import Path
import json
import re
import shutil
import subprocess

import pytest

from geostudio.web_app.reconciliation import options

ROOT = Path(__file__).resolve().parents[1] / "geostudio/web_app/static"
HTML = (ROOT / "index.html").read_text("utf-8")
CSS = (ROOT / "styles.css").read_text("utf-8")
JS = (ROOT / "map.js").read_text("utf-8")


def test_hidden_reconciliation_settings_keep_backend_defaults():
    assert 'id="recon-small"' not in HTML
    assert 'id="recon-tolerance"' not in HTML
    assert '"recon-small"' not in JS
    assert '"recon-tolerance"' not in JS
    assert 'Za małe poligony (ha)' in HTML
    assert 'aria-describedby="recon-minimum-explanation"' in HTML
    assert 'id="recon-minimum-explanation"' in HTML
    assert '<details class="recon-minimum-help">' in HTML
    assert 'nie są uwzględniane w rozliczeniu' in HTML
    for mode in ("area", "percent"):
        cfg = options({"minimum": 10, "adjustmentMode": mode})
        assert cfg["small"] == 40
        assert cfg["tolerance"] == 10
        assert cfg["adjustmentMode"] == mode
    # Existing callers can still explicitly provide both options.
    assert options({"small": 80, "tolerance": 20})["small"] == 80
    assert options({"small": 80, "tolerance": 20})["tolerance"] == 20


def test_reconciliation_settings_send_only_active_limit_and_use_server_defaults():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    start = JS.index("  function reconSettings(){")
    end = JS.index("  async function calculateReconciliation", start)
    script = """
const assert=require("node:assert/strict");
const values={"recon-minimum":{value:"0.0010"},
 "recon-excess":{value:"0.1000"},
 "recon-adjustment-percent":{value:"10"},
 "recon-adjustment-mode":{value:"area"},
 "recon-force":{checked:false}};
const $=id=>{assert.ok(id in values,id);return {...values[id],checkValidity:()=>true};};
""" + JS[start:end] + """
assert.deepEqual(reconSettings(),{fallback:false,force:false,adjustmentMode:"area",minimum:10,excess:1000});
values["recon-adjustment-mode"].value="percent";
assert.deepEqual(reconSettings(),{fallback:false,force:false,adjustmentMode:"percent",minimum:10,adjustmentPercentBp:1000});
values["recon-minimum"].value="0.0025";
assert.equal(reconSettings().minimum,25);
"""
    subprocess.run([node, "-e", script], check=True, capture_output=True, text=True)


def test_inspector_keeps_all_tabs_and_panels_with_accessible_icons():
    tabs = ("object", "divisions", "inventory", "reconciliation", "compartments", "completion")
    for name in tabs:
        assert HTML.count(f'id="inspector-tab-{name}"') == 1
        assert HTML.count(f'id="inspector-pane-{name}"') == 1
        assert f'aria-controls="inspector-pane-{name}"' in HTML
        assert f'aria-labelledby="inspector-tab-{name}"' in HTML
        button = re.search(rf'<button[^>]*id="inspector-tab-{name}"[^>]*>.*?</button>', HTML, re.S)
        assert button and '<svg ' in button.group(0) and 'aria-hidden="true"' in button.group(0)
    assert HTML.count('class="inspector-nav-group"') == 2
    assert "Wybrany obiekt" in HTML and "Narzędzia mapy" in HTML
    assert ".inspector-nav-items" in CSS
    assert "grid-auto-columns:minmax(0,1fr)" in CSS
    assert ".right-panel #inspector-data,.right-panel .inspector-recon-panel" in CSS
    assert ".right-panel .inspector-tabs button[aria-selected=\"true\"]" in CSS
    assert ".right-panel .inspector-tabs button:focus-visible" in CSS
    assert '["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End"]' in JS
