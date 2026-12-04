#!/usr/bin/env bash
set -euo pipefail
project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$project_dir"
region="${1:-us-east-1}"
uv sync --project app --python 3.11 --frozen
python3 scripts/prepare_image.py --region "$region"
mkdir -p .local/docker-config
docker --config "$project_dir/.local/docker-config" build \
  --platform linux/arm64 -t finance-box-demo:direct app
exec app/.venv/bin/python scripts/deploy.py deploy --region "$region"
