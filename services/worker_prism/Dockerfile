FROM python:3.11-slim-bookworm

WORKDIR /app

ENV PYTHONPATH=/app

# Install git CLI for cloning/pushing repositories (isolated from DB worker)
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system irides \
 && useradd --system --gid irides --create-home irides

COPY packages/core/ /app/core/
COPY packages/prism/ /app/prism/
COPY services/worker_prism/ /app/worker_prism/

RUN pip install --no-cache-dir -r /app/core/requirements.txt \
 && pip install --no-cache-dir -e /app/core \
 && pip install --no-cache-dir -e "/app/prism[all]" \
 && pip install --no-cache-dir -r /app/worker_prism/requirements.txt \
 && chown -R irides:irides /app

USER irides

CMD ["python", "-m", "worker_prism.irides_prism_worker.main"]
