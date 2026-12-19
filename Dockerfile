# SmartDesk AI — one image, two roles (FastAPI backend / Streamlit UI), selected by the
# command. Uses the full python:3.12 image (not -slim) so native deps that some transitive
# packages build from source — e.g. chroma-hnswlib — have a toolchain available without
# hunting system libraries. Slim down later behind a verified build if image size matters.
FROM python:3.12

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Storage defaults point at the mounted volume (see docker-compose.yml).
    CHROMA_PATH=/data/chroma \
    TICKET_MAP_PATH=/data/tickets.db

# curl is used by the compose healthcheck; everything else is already in the base image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install the package first (its own layer) so dependency installs cache across KB edits.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Runtime data the service needs at run time: the knowledge base (for `smartdesk ingest`)
# and the entrypoint that builds the index on first boot.
COPY kb ./kb
# Streamlit reads its theme from ./.streamlit; it pins the UI to light (see config.toml).
COPY .streamlit ./.streamlit
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

EXPOSE 8000 8501

# The entrypoint optionally ingests (when SMARTDESK_INGEST_ON_START=1), then execs the
# command. Default command is the API; the UI overrides it in compose.
ENTRYPOINT ["entrypoint.sh"]
CMD ["smartdesk", "serve", "--host", "0.0.0.0", "--port", "8000"]
