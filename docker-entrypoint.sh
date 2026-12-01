#!/bin/sh
# Starts uvicorn; terminates TLS itself when TLS_CERT_FILE and TLS_KEY_FILE are set.
set -e
args="--host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips=* --factory"
if [ -n "$TLS_CERT_FILE" ] || [ -n "$TLS_KEY_FILE" ]; then
  if [ ! -r "$TLS_CERT_FILE" ] || [ ! -r "$TLS_KEY_FILE" ]; then
    echo "TLS_CERT_FILE and TLS_KEY_FILE must both point to readable files" >&2
    exit 1
  fi
  args="$args --ssl-certfile $TLS_CERT_FILE --ssl-keyfile $TLS_KEY_FILE"
fi
set -f
# shellcheck disable=SC2086
exec python -m uvicorn app.main:app_factory $args
