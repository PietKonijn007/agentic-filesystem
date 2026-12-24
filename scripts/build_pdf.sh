#!/usr/bin/env bash
# Print docs/architecture.html to docs/architecture.pdf. Run scripts/build_architecture.py first. Needs Google Chrome.
set -euo pipefail
cd "$(dirname "$0")/.."
"${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" --headless --disable-gpu --no-pdf-header-footer \
  --print-to-pdf=docs/architecture.pdf "file://$PWD/docs/architecture.html"
