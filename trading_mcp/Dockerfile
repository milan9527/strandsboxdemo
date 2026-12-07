FROM finance-box-demo:direct
USER root
COPY trading_mcp/*.py /opt/paper-trading/
COPY web/backend/attack_fixtures.py /opt/paper-trading/attack_fixtures.py
RUN mkdir -p /home/bedrock_agentcore/trading-state \
    && chown bedrock_agentcore:bedrock_agentcore /home/bedrock_agentcore/trading-state \
    && chmod 0555 /opt/paper-trading \
    && chmod 0444 /opt/paper-trading/*.py
USER bedrock_agentcore
EXPOSE 8000
ENTRYPOINT ["/app/.venv/bin/python", "/opt/paper-trading/server.py"]
