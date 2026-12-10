#!/bin/sh
set -eu
(
    last=''
    while sleep 5; do
        next=$(sha256sum /certs/fullchain.pem /certs/private.key 2>/dev/null || true)
        if [ "$next" != "$last" ]; then
            if nginx -t >/dev/null 2>&1; then nginx -s reload >/dev/null 2>&1 || true; last=$next; fi
        fi
    done
) &
exec nginx -g 'daemon off;'
