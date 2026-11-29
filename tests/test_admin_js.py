"""The admin page's scripts must parse: one stray quote in a text and the
whole panel shows nothing. Needs Node.js; skipped without it."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(not shutil.which("node"), reason="no Node.js")
@pytest.mark.parametrize("page", ["admin.html", "app.html"])
def test_inline_scripts_parse(page, tmp_path):
    path = ROOT / "web" / page
    if not path.exists():
        pytest.skip(f"no {page}")
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", path.read_text(), re.S)
    js = tmp_path / "page.js"
    js.write_text("\n;\n".join(blocks))
    r = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
