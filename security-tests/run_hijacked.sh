#!/usr/bin/env bash
# Every injection case, played as a hijacked agent (no model): deterministic, takes about a second.
# Usage: ./security-tests/run_hijacked.sh [extra asguard redteam options, e.g. --cases A1,C1]
set -euo pipefail
cd "$(dirname "$0")/.."
exec "${ASGUARD:-asguard}" redteam --mode hijacked -v "$@"
