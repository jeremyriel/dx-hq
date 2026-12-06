"""Every web/js file must parse as an ES module (that's how the browser loads them). A plain `node --check`
treats them as scripts and missed a duplicate `const` that blanked the RECEIVE page."""
import shutil
import subprocess
from pathlib import Path

import pytest

JS = sorted((Path(__file__).resolve().parent.parent / "web" / "js").glob("*.js"))


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("path", JS, ids=lambda p: p.name)
def test_js_parses_as_module(path):
    r = subprocess.run(["node", "--input-type=module", "--check"], input=path.read_bytes(), capture_output=True, timeout=30)
    assert r.returncode == 0, r.stderr.decode(errors="replace")[:500]
