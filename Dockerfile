ARG BASE_IMAGE=logistics-python-runtime:offline
FROM ${BASE_IMAGE}
WORKDIR /app
COPY src src
COPY prompts prompts
COPY data/generated data/generated
ENV PYTHONPATH=/app/src PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
RUN python -c "from fastmcp import FastMCP; from logistics_ma.tools import create_mcp; create_mcp()"
CMD ["python","-m","logistics_ma.tools"]
