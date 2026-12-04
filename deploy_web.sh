#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$project_dir"
region="${1:-us-east-1}"
uv sync --project app --python 3.11 --frozen
if [[ ! -f .local/deployment.json ]]; then
  bash deploy.sh "$region"
  app/.venv/bin/python tests/test_identity_cloud.py
  app/.venv/bin/python scripts/deploy.py activate --region "$region"
fi
app/.venv/bin/python scripts/deploy_web.py foundation --region "$region"
npm --prefix web/frontend ci
npm --prefix web/frontend run build
mkdir -p .local/docker-config
docker --config "$project_dir/.local/docker-config" build \
  --platform linux/arm64 -t finance-box-web:latest web/backend
app/.venv/bin/python scripts/deploy_web.py distribution --region "$region"
app/.venv/bin/python scripts/deploy_web.py backend --region "$region"
app/.venv/bin/python scripts/deploy_web.py frontend --region "$region"
app/.venv/bin/python scripts/deploy_web.py status --region "$region"
