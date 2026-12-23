#!/bin/sh
# Container entrypoint: optionally build the knowledge-base index on first boot, then run
# the given command. Only the API role sets SMARTDESK_INGEST_ON_START=1 (the index needs an
# OpenAI key and is read by the backend); the UI role leaves it unset and skips straight to
# Streamlit, which talks to the backend over HTTP and needs no index.
set -e

# Started as root: hand /data to the unprivileged app user, then re-run this script as it.
# A volume made by an older image (which ran as root) holds root-owned files the app could
# not write; this fixes them in place, so no `docker compose down -v` is needed. Nothing
# after this block, including ingest and the server, ever runs as root.
if [ "$(id -u)" = "0" ]; then
    mkdir -p /data
    find /data ! -user smartdesk -exec chown smartdesk:smartdesk {} +
    # setpriv keeps root's environment; HOME must follow the user (Streamlit reads ~/.streamlit).
    export HOME=/home/smartdesk
    exec setpriv --reuid=smartdesk --regid=smartdesk --init-groups "$0" "$@"
fi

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
