#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
project_root="$(cd -- "$script_dir/.." && pwd)"
python_bin="${PYTHON_BIN:-$project_root/backend/.venv/bin/python}"

if [[ ! -x "$python_bin" ]]; then
  python_bin="python3"
fi

demo_model_enabled="${NIMBUS_DEMO_ENABLE_MODEL:-0}"
if [[ "$demo_model_enabled" != "1" ]]; then
  demo_model_enabled="0"
  export ANTHROPIC_API_KEY=""
  export CLAUDE_CODE_OAUTH_TOKEN=""
  echo "Model calls disabled; investigations use local evidence checks and fallback steps."
fi

limit="${1:-1000}"
if [[ ! "$limit" =~ ^[1-9][0-9]*$ ]]; then
  echo "Usage: $0 [positive investigation limit]" >&2
  exit 2
fi

if command -v docker >/dev/null 2>&1 \
  && docker compose ps --services --status running 2>/dev/null | grep -qx backend; then
  docker compose exec -T \
    -e "NIMBUS_DEMO_ENABLE_MODEL=$demo_model_enabled" \
    -e "ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY:-}" \
    -e "CLAUDE_CODE_OAUTH_TOKEN=${CLAUDE_CODE_OAUTH_TOKEN:-}" \
    backend sh -lc '
      set -e
      cd /app
      PYTHONPATH=. python -m apps.development.seed_audit_scenarios \
        > exports/demo-scenario-seed-run.log 2>&1
      PYTHONPATH=. python -m apps.development.investigate_audit_scenarios "$1" \
        > exports/demo-agent-investigation-run.log 2>&1
      PYTHONPATH=. python -m apps.development.export_demo_activity
      cat exports/demo-scenario-seed-run.log
      cat exports/demo-agent-investigation-run.log
    ' -- "$limit"
  exit
fi

cd "$project_root/backend"
PYTHONPATH=. "$python_bin" -m apps.development.seed_audit_scenarios \
  > "$project_root/exports/demo-scenario-seed-run.log" 2>&1
PYTHONPATH=. "$python_bin" -m apps.development.investigate_audit_scenarios "$limit" \
  > "$project_root/exports/demo-agent-investigation-run.log" 2>&1
PYTHONPATH=. "$python_bin" -m apps.development.export_demo_activity
cat "$project_root/exports/demo-scenario-seed-run.log"
cat "$project_root/exports/demo-agent-investigation-run.log"
