#!/bin/sh
# Docker creates a missing bind-mounted folder (./data) as root, and a `docker compose exec`
# run as root can leave root-owned files behind: give /data back to the app's user, then
# drop root and run the app as that user. Started with --user already: run as is.
set -e
if [ "$(id -u)" = 0 ]; then
  find /data -maxdepth 1 ! -user bf -exec chown -R bf:bf {} +
  exec setpriv --reuid=bf --regid=bf --init-groups "$@"
fi
exec "$@"
