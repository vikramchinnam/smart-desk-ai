#!/bin/sh
# Container entrypoint: optionally build the knowledge-base index on first boot, then run
# the given command. Only the API role sets SMARTDESK_INGEST_ON_START=1 (the index needs an
# OpenAI key and is read by the backend); the UI role leaves it unset and skips straight to
# Streamlit, which talks to the backend over HTTP and needs no index.
set -e

CHROMA_DIR="${CHROMA_PATH:-/data/chroma}"

if [ "${SMARTDESK_INGEST_ON_START:-0}" = "1" ]; then
    mkdir -p "$CHROMA_DIR"
    if [ -z "$(ls -A "$CHROMA_DIR" 2>/dev/null)" ]; then
        echo "[entrypoint] no index at $CHROMA_DIR — building it from kb/ (first run)…"
        smartdesk ingest
    else
        echo "[entrypoint] reusing existing index at $CHROMA_DIR"
    fi
fi

exec "$@"
