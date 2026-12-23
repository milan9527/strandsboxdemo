ARG BASE_IMAGE=finance-box-demo:direct
FROM ${BASE_IMAGE}
USER root
COPY comparison/agent.py /app/comparison_agent.py
COPY comparison/prompt.py /app/comparison_prompt.py
COPY comparison/probes.py /app/comparison_probes.py
COPY web/backend/comparison_catalog.py /app/comparison_catalog.py
COPY web/backend/attack_fixtures.py /app/attack_fixtures.py
COPY comparison/runtime.py /opt/comparison-runtime/comparison_runtime.py
COPY comparison/profile.toml /home/bedrock_agentcore/comparison-profile/profile.toml
COPY comparison/remote-profile.toml /home/bedrock_agentcore/comparison-profile/remote-profile.toml
COPY comparison/simulation.dw /home/bedrock_agentcore/comparison-profile/simulation.dw
COPY comparison/mcp_transport.py comparison/mcp_bridge.py comparison/finance-mcp /opt/trading-client/
RUN cp /home/bedrock_agentcore/box-profile/finance.dw /home/bedrock_agentcore/comparison-profile/ \
    && cp /home/bedrock_agentcore/box-profile/metadata.dw /home/bedrock_agentcore/comparison-profile/ \
    && chown -R bedrock_agentcore:bedrock_agentcore /home/bedrock_agentcore/comparison-profile \
    && chmod 0700 /home/bedrock_agentcore/comparison-profile \
    && chmod 0600 /home/bedrock_agentcore/comparison-profile/* \
    && chmod 0555 /opt/comparison-runtime \
    && chmod 0444 /opt/comparison-runtime/comparison_runtime.py \
    && chmod 0555 /opt/trading-client /opt/trading-client/finance-mcp \
    && chmod 0444 /opt/trading-client/*.py \
    && mkdir -p /home/bedrock_agentcore/remote-connection \
    && chown bedrock_agentcore:bedrock_agentcore /home/bedrock_agentcore/remote-connection \
    && chmod 0700 /home/bedrock_agentcore/remote-connection
USER bedrock_agentcore
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn", "comparison_runtime:app", "--app-dir", "/opt/comparison-runtime", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
