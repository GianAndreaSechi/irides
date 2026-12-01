FROM python:3.11-slim-bookworm

WORKDIR /app

ENV PYTHONPATH=/app

# git is required for `irides prism` repository cloning and PR workflows
RUN apt-get update \
 && apt-get install -y --no-install-recommends git openssh-client \
 && rm -rf /var/lib/apt/lists/*

COPY packages/core/ /app/core/
COPY packages/cli/ /app/cli/
COPY packages/prism/ /app/prism/
COPY packages/enrichment/ /app/enrichment/

# Install core (with redis extra), CLI, Prism, and Enrichment plugins.
RUN pip install --no-cache-dir -r /app/core/requirements.txt \
 && pip install --no-cache-dir -e "/app/core[redis]" \
 && pip install --no-cache-dir --no-deps -e /app/cli \
 && pip install --no-cache-dir -e "/app/prism[all]" \
 && pip install --no-cache-dir -e "/app/enrichment[all]"

ENTRYPOINT ["irides"]
CMD ["configurations"]
