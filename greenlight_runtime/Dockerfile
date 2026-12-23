ARG BASE_IMAGE=finance-box-demo:direct
FROM ${BASE_IMAGE}
USER root
COPY web/backend/greenlight /app/greenlight
COPY greenlight_runtime/agent.py /app/greenlight_agent.py
COPY gateway_policy/client.py /app/gateway_client.py
COPY greenlight_runtime/runtime.py /opt/greenlight-runtime/greenlight_runtime.py
COPY greenlight_runtime/mcp_server.py greenlight_runtime/greenlight-mcp /opt/greenlight-service/
COPY greenlight_runtime/profile.toml /home/bedrock_agentcore/greenlight-policy/profile.toml
RUN mkdir -p /home/bedrock_agentcore/greenlight-state \
    && rm -rf /app/greenlight/models \
    && chmod 0555 /opt/greenlight-service/greenlight-mcp \
    && chmod 0444 /opt/greenlight-service/mcp_server.py /opt/greenlight-runtime/greenlight_runtime.py \
    && chown -R bedrock_agentcore:bedrock_agentcore /home/bedrock_agentcore/greenlight-policy /home/bedrock_agentcore/greenlight-state \
    && chmod 0700 /home/bedrock_agentcore/greenlight-policy /home/bedrock_agentcore/greenlight-state
USER bedrock_agentcore
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn", "greenlight_runtime:app", "--app-dir", "/opt/greenlight-runtime", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
