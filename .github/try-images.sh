#!/usr/bin/env bash
# Starts the receiver and the add-on for HTTPS with one line each, as the guides do, and opens a page through both:
#   .github/try-images.sh IMAGE HTTPS-IMAGE [PLATFORM]
# The add-on can't reach Let's Encrypt here, so it answers with a certificate of its own.
set -euo pipefail
platform=${3:-linux/amd64}
name=try-groovesignal.duckdns.org
clean() { docker rm -fv try-receiver try-https > /dev/null 2>&1 || true; docker network rm try > /dev/null 2>&1 || true; }
clean
trap 'status=$?; if [ $status != 0 ]; then docker logs try-receiver || true; docker logs try-https || true; fi; clean; exit $status' EXIT
docker network create try > /dev/null
docker run -d --name try-receiver --network try --platform "$platform" -p 127.0.0.1:18080:8080 "$1"
curl -fsS --retry 60 --retry-delay 1 --retry-all-errors -o /dev/null http://127.0.0.1:18080/page/welcome
curl -fsS http://127.0.0.1:18080/page/welcome | grep '"first": true'
docker run -d --name try-https --network try --platform "$platform" -p 127.0.0.1:18443:8443 --add-host acme-v02.api.letsencrypt.org:127.0.0.1 \
  -e DUCKDNS_NAME="$name" -e DUCKDNS_TOKEN=none -e RECEIVER=http://try-receiver:8080 "$2"
curl -fsSk --retry 60 --retry-delay 1 --retry-all-errors --resolve "$name:18443:127.0.0.1" "https://$name:18443/watch" | grep -o '<title>.*</title>'
if [ -f firmware/release/signed.json ] && [ -f firmware/release/firmware.bin ]; then  # the signed firmware is in it
  docker exec try-receiver sha256sum /app/firmware/release/firmware.bin | grep "$(jq -r .sha256 firmware/release/signed.json)"
fi
echo "Both work on $platform."
