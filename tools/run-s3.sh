#!/usr/bin/env bash
# Stage 3 final benchmark kit for macOS and Linux: builds the programs, runs every experiment, zips the results.
#   bash tools/run-s3.sh "YourName"
# macOS needs the Xcode command line tools (xcode-select --install) and OpenMP from Homebrew: brew install libomp
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="${1:-}"
[ $# -gt 0 ] && shift
while [ -z "$NAME" ]; do read -r -p "Type your name (English, no spaces) and press Enter: " NAME; NAME="${NAME// /}"; done
NAME="${NAME// /}"
PY="$(command -v python3 || command -v python || true)"
[ -n "$PY" ] || { echo "Python 3 is needed (macOS: xcode-select --install; Linux: your package manager)."; exit 1; }
echo "== building"
bash build.sh
# ${1+"$@"}: the extra arguments, safe with set -u on the bash 3.2 that macOS ships
"$PY" tools/run_s3.py --bin build --out "results-s3/$NAME" ${1+"$@"}
( cd results-s3 && rm -f "$NAME.zip" && { command -v zip >/dev/null 2>&1 && zip -qr "$NAME.zip" "$NAME" || tar -czf "$NAME.tar.gz" "$NAME"; } )
echo
echo "Done. The results are in results-s3/$NAME (and its .zip or .tar.gz); the summary is in results-s3/$NAME/summary.txt."
