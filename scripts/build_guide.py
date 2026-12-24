#!/usr/bin/env python3
"""Build docs/demo-guide.html from the template, the architecture (run build_architecture.py first) and the project's source files."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["scripts/deploy.sh", "scripts/demo.py", "infra/foundation.yaml", "infra/storage.yaml",
         "infra/runtime.yaml", "infra/clone.yaml", "infra/data.yaml", "infra/security.yaml", "agent/Dockerfile", "agent/requirements.in", "agent/requirements.txt", "agent/agent.py", "agent/server.py",
         "agent/fileops.py", "ops/handler.py",
         "infra/benchmark.yaml", "infra/mcp-remote.yaml", "scripts/benchmark.py", "benchmark/Dockerfile", "benchmark/requirements.txt",
         "benchmark/main.py", "benchmark/documents.py", "benchmark/corpus.py"]
STATUS = """<div class="band" style="padding-block:20px 0"><div><p><strong>Tested on 24 December 2026</strong>
in us-east-1, in one AWS account on the smallest FSx for ONTAP system. Most measured times come from single runs
on small sample data; the last scene was measured with up to 300 agents. They show what to expect in this lab, not what a production system will do.</p></div></div>"""

data = json.dumps({f: (ROOT / f).read_text() for f in FILES}).replace("<", "\\u003c")
html = (ROOT / "docs/guide/template.html").read_text()
html = html.replace("<!--STATUS-->", STATUS).replace("<!--ARCHITECTURE-->", (ROOT / "docs/guide/architecture.html").read_text()).replace("/*FILES*/", data)
(ROOT / "docs/demo-guide.html").write_text(html)
print("docs/demo-guide.html", len(html), "bytes")
