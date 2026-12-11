#!/usr/bin/env bash
# Every injection case with a real model: the text is planted, the model runs the operator's request.
# Model: ASGUARD_MODEL=provider:model (default in asguard/models.py: local Ollama Qwen3-30B).
#   ./security-tests/run_model.sh                          # twin only vs full guard, all cases
#   ASGUARD_MODEL=anthropic:claude-sonnet-5-5 ./security-tests/run_model.sh --cases A1,C1
set -euo pipefail
cd "$(dirname "$0")/.."
exec "${ASGUARD:-asguard}" redteam --mode model --settings twin,asguard -v "$@"
