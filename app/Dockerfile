FROM public.ecr.aws/docker/library/python:3.12-slim-trixie

RUN apt-get update && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir uv \
    && useradd -m -u 1000 bedrock_agentcore

WORKDIR /app
ENV UV_NO_CACHE=1 UV_COMPILE_BYTECODE=1 UV_NO_PROGRESS=1 \
    PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"

COPY .box-dist/box-release.env /tmp/box-release.env
RUN . /tmp/box-release.env \
    && curl -fsSL --retry 3 -o /tmp/box.tar.gz \
       "https://github.com/${BOX_REPO}/releases/download/v${BOX_VERSION}/${BOX_ASSET}" \
    && echo "${BOX_SHA256}  /tmp/box.tar.gz" | sha256sum -c - \
    && mkdir -p /opt/box \
    && tar -xzf /tmp/box.tar.gz -C /opt/box --no-same-owner \
    && rm /tmp/box.tar.gz /tmp/box-release.env

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY --chown=bedrock_agentcore:bedrock_agentcore . .
RUN uv sync --frozen --no-dev \
    && mkdir -p /opt/finance /opt/identity /home/bedrock_agentcore/finance-state \
    && mv /app/identity_runtime.py /opt/identity/ \
    && cp -a /app/finance_mcp/. /opt/finance/ \
    && chmod 0755 /opt/finance/finance-mcp \
    && chown -R bedrock_agentcore:bedrock_agentcore /home/bedrock_agentcore/finance-state \
    && rm -rf /app/finance_mcp \
    && /usr/local/bin/python -m pip uninstall -y uv

COPY --chown=bedrock_agentcore:bedrock_agentcore .box-dist/ /home/bedrock_agentcore/box-profile/
RUN chmod 0700 /home/bedrock_agentcore/box-profile \
    && find /home/bedrock_agentcore/box-profile -type f -exec chmod 0600 {} + \
    && rm -f /home/bedrock_agentcore/box-profile/box-release.env \
    && rm -rf /app/.box-dist \
    && chown bedrock_agentcore:bedrock_agentcore /app \
    && /opt/box/box --version

USER bedrock_agentcore
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn", "identity_runtime:app", "--app-dir", "/opt/identity", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
