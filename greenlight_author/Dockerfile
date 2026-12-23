FROM public.ecr.aws/docker/library/rust:1.97.1-slim-trixie AS dogwood
RUN cargo install --locked --root /opt/dogwood dogwood-cli@1.1.0

FROM finance-box-demo:direct
USER root
COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv
COPY --from=dogwood /opt/dogwood/bin/dogwood /usr/local/bin/dogwood
COPY web/backend/greenlight /app/greenlight
COPY greenlight_author /opt/greenlight-author
RUN /app/.venv/bin/python /opt/greenlight-author/install_cli.py \
    && GREENLIGHT_TOOLKIT_DIR=/opt/aws-greenlight /app/.venv/bin/python -m greenlight.install_model \
    && cd /opt/aws-greenlight/aws-greenlight-for-agents/plugins/greenlight-for-agents/skills/agent-policies \
    && UV_PROJECT_ENVIRONMENT=/opt/greenlight-venv uv sync --project scripts --frozen \
    && chmod -R a+rX /opt/aws-greenlight /opt/greenlight-venv
ENV GREENLIGHT_PLUGIN=/opt/aws-greenlight/aws-greenlight-for-agents/plugins/greenlight-for-agents \
    GREENLIGHT_DOGWOOD=/usr/local/bin/dogwood UV_PROJECT_ENVIRONMENT=/opt/greenlight-venv UV_NO_SYNC=1 \
    CLAUDE_CODE_USE_BEDROCK=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
USER bedrock_agentcore
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn", "runtime:app", "--app-dir", "/opt/greenlight-author", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
