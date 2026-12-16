#!/bin/sh
# Ensures the data volume is writable by the unprivileged app user, then drops
# root privileges. Existing installs may have a root-owned ./data directory.
set -e
if [ "$(id -u)" = "0" ]; then
    chown -R oura:oura /data 2>/dev/null || echo "warning: could not chown /data" >&2
    exec setpriv --reuid=oura --regid=oura --init-groups -- "$@"
fi
exec "$@"
