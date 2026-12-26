#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev,postgres,otel]'
mkdir -p bin
(cd fixture && go build -trimpath -o ../bin/fixture .)
.venv/bin/python scripts/seed_examples.py
echo 'Run .venv/bin/tracedelta serve --binary bin/fixture'
