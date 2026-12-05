#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 scripts/build_corpus.py >/dev/null
python3 scripts/train_ac_model.py
python3 -m eval.eval
python3 -m panel.app --port 8070
