#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PATH="/opt/homebrew/bin:/opt/homebrew/opt/mysql@8.4/bin:$PATH"
if [[ ! -x .venv/bin/python ]]; then
  python3.12 -m venv .venv
  .venv/bin/python -m pip install -r requirements.lock
fi
if [[ ! -e .env ]]; then cp .env.example .env; fi
# Load via python-dotenv so local passwords and paths are never executed as shell code.
exec .venv/bin/python -m lab.launch "$@"
