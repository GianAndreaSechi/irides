FROM python:3.11-slim-bookworm

WORKDIR /app

ENV PYTHONPATH=/app

# Worker depends only on core — no api package needed
COPY packages/core/ /app/core/
COPY services/worker/ /app/worker/

RUN pip install --no-cache-dir -r /app/core/requirements.txt \
 && pip install --no-cache-dir -e /app/core \
 && pip install --no-cache-dir -r /app/worker/requirements.txt

CMD ["python", "-m", "worker.irides_worker.main"]
