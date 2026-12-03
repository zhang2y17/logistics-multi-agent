ARG BASE_IMAGE=logistics-python-runtime:offline
FROM ${BASE_IMAGE}
WORKDIR /app
COPY src src
COPY prompts prompts
COPY data/generated data/generated
ENV PYTHONPATH=/app/src PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 BIND_HOST=0.0.0.0
RUN python -c "import celery,redis,psycopg,pyoxigraph,langgraph.graph; from langgraph.checkpoint.postgres import PostgresSaver"
CMD ["python","-m","logistics_ma.service"]
