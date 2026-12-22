FROM python:3.12-slim

WORKDIR /app

COPY mcp_server/requirements.txt /app/mcp_server/requirements.txt
RUN pip install --no-cache-dir -r /app/mcp_server/requirements.txt

COPY mcp_server /app/mcp_server

WORKDIR /app/mcp_server
ENV MCP_HOST=0.0.0.0
ENV MCP_PATH=/mcp

EXPOSE 8001

CMD ["python", "-m", "src.main"]
