ARG BASE_IMAGE=finance-box-demo:direct
FROM ${BASE_IMAGE}
USER root
COPY gateway_policy/agent.py /app/gateway_agent.py
COPY gateway_policy/client.py /app/gateway_client.py
COPY comparison/prompt.py /app/comparison_prompt.py
COPY web/backend/comparison_catalog.py web/backend/attack_fixtures.py web/backend/gateway_catalog.py /app/
USER bedrock_agentcore
ENTRYPOINT ["/app/.venv/bin/python", "-m", "uvicorn", "gateway_agent:app", "--app-dir", "/app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
