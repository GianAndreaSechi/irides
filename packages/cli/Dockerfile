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

# Install core (with redis extra), CLI, and Prism plugin.
RUN pip install --no-cache-dir -r /app/core/requirements.txt \
 && pip install --no-cache-dir -e "/app/core[redis]" \
 && pip install --no-cache-dir --no-deps -e /app/cli \
 && pip install --no-cache-dir -e "/app/prism[all]"

ENTRYPOINT ["irides"]
CMD ["configurations"]
