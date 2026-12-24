#!/usr/bin/env python3
"""Build docs/demo-guide.html from the template and the project's real source files."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["scripts/deploy.sh", "scripts/demo.py", "infra/foundation.yaml", "infra/storage.yaml",
         "infra/runtime.yaml", "infra/clone.yaml", "probe/Dockerfile", "probe/server.py",
         "probe/fileops.py", "ops/handler.py"]
# Remove once every scene has passed in AWS.
STATUS = """<div class="band" style="padding-block:20px 0"><div class="warn"><p><strong>Draft.</strong>
The templates and scripts pass validation, but the scenes have not all been confirmed in AWS yet.
Don't rely on this version for a live customer demo.</p></div></div>"""

data = json.dumps({f: (ROOT / f).read_text() for f in FILES}).replace("<", "\\u003c")
html = (ROOT / "docs/guide/template.html").read_text()
html = html.replace("<!--STATUS-->", STATUS).replace("/*FILES*/", data)
(ROOT / "docs/demo-guide.html").write_text(html)
print("docs/demo-guide.html", len(html), "bytes")
