#!/usr/bin/env bash
# Print docs/architecture.html, or docs/<name>.html, to PDF. Build the page first. Needs Google Chrome.
# Usage: scripts/build_pdf.sh [architecture|business-case]
set -euo pipefail
cd "$(dirname "$0")/.."
name=${1:-architecture}
page=$PWD/docs/.print-$$.html # next to the page, so that site.css and site.js load
trap 'rm -f "$page"' EXIT
sed 's/<details>/<details open>/g' "docs/$name.html" >"$page" # paper can't unfold
"${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" --headless --disable-gpu --no-pdf-header-footer \
  --virtual-time-budget=5000 --print-to-pdf="docs/$name.pdf" "file://$page"
