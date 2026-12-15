#!/bin/sh
# Container entry point: make the data disk writable by the app user, then run one app process as that user.
set -eu
mkdir -p /data/tokens
chown -R runner /data
chmod 700 /data /data/tokens
# --proxy-headers: the host's HTTPS proxy says the visitor used https and gives their address (used to limit
# sign-in attempts). Only the platform's proxy can reach this port, so its forwarded headers are trusted.
exec setpriv --reuid=runner --regid=runner --clear-groups \
    uvicorn app:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips='*' --no-access-log --no-server-header
