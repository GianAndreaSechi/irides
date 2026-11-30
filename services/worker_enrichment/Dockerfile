FROM python:3.11-slim-bookworm

WORKDIR /app

ENV PYTHONPATH=/app

RUN groupadd --system irides \
 && useradd --system --gid irides --create-home irides

COPY packages/core/ /app/core/
COPY packages/enrichment/ /app/enrichment/
COPY services/worker_enrichment/ /app/worker_enrichment/

RUN pip install --no-cache-dir -r /app/core/requirements.txt \
 && pip install --no-cache-dir -e /app/core \
 && pip install --no-cache-dir -e "/app/enrichment[all]" \
 && pip install --no-cache-dir -r /app/worker_enrichment/requirements.txt \
 && chown -R irides:irides /app

USER irides

CMD ["python", "-m", "worker_enrichment.irides_enrichment_worker.main"]
