# SmartDesk AI — one image, two roles (FastAPI backend / Streamlit UI), selected by the
# command. Two stages on python:3.12-slim: the build stage has a compiler for any dependency
# that builds from source and installs everything into a virtualenv; the runtime stage copies
# only that virtualenv and the app's files, so no toolchain or pip cache ships.

# --- build: install the package and its dependencies into /opt/venv ----------------------
FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# A toolchain, in case a dependency has no wheel for this platform (e.g. chroma-hnswlib on
# some architectures). It stays in this stage.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# --- runtime -----------------------------------------------------------------------------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    # Storage defaults point at the mounted volume (see docker-compose.yml).
    CHROMA_PATH=/data/chroma \
    TICKET_MAP_PATH=/data/tickets.db

# The app runs as an unprivileged user. The container starts as root only so the entrypoint
# can hand /data (possibly a volume from an older, root-run image) to that user before
# dropping privileges with setpriv (util-linux, already in the base image).
RUN useradd --create-home --uid 1000 smartdesk \
    && mkdir -p /data \
    && chown smartdesk:smartdesk /data

COPY --from=build /opt/venv /opt/venv

WORKDIR /app
# The UI is started from its source path (`streamlit run src/smartdesk/ui/...`), the knowledge
# base feeds `smartdesk ingest` on first boot, and .streamlit pins the UI's light theme.
COPY src ./src
COPY kb ./kb
COPY .streamlit ./.streamlit
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/entrypoint.sh

EXPOSE 8000 8501

# The entrypoint optionally ingests (when SMARTDESK_INGEST_ON_START=1), then execs the
# command. Default command is the API; the UI overrides it in compose.
ENTRYPOINT ["entrypoint.sh"]
CMD ["smartdesk", "serve", "--host", "0.0.0.0", "--port", "8000"]
