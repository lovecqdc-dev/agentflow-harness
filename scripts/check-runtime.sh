#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../agentflow-runtime"
if [ ! -d ".venv" ]; then python -m venv .venv; fi
source .venv/bin/activate
pip install -r requirements.txt
pytest
