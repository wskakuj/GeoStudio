from pathlib import Path
import shutil
import subprocess
import pytest


def test_share_hit_detection():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    path = Path(__file__).resolve().parents[1] / "geostudio/web_app/static/share/viewer.js"
    script = r"""
const assert=require("node:assert/strict"),fs=require("node:fs");
const code=fs.readFileSync(process.argv[1],"utf8");
const part=code.slice(code.indexOf("function hitTest("),code.indexOf("function inspect("));
const polygon=(size)=>({code:"5216",closed:true,areaM2:size*size,geometry:[[[0,0],[size,0],[size,size],[0,size]]]});
const features=[polygon(100),polygon(40),{code:"5214",closed:false,geometry:[[[60,20],[60,80]]]}];
const visible=new Set(["5216","5214"]);
const hit=new Function("features","visible","point",part+";return hitTest;")(features,visible,p=>p);
assert.equal(hit(20,20),1);
assert.equal(hit(80,80),0);
assert.equal(hit(62,50),2);
assert.equal(hit(150,150),null);
visible.delete("5214");
assert.equal(hit(62,50),0);
"""
    result = subprocess.run([node, "-e", script, str(path)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
