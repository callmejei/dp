#!/bin/sh
# Builds release/data-product-studio-<version>.zip, with the finished UI inside. Needs Docker.
set -e
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
root=$(pwd -W 2>/dev/null || pwd)
docker build -q -t dps-hub-ui:local hub-ui >/dev/null
docker build -q -f deploy/docker/test.Dockerfile -t dps-test:local . >/dev/null
mkdir -p release
id=$(docker create dps-hub-ui:local)
trap 'docker rm $id >/dev/null; rm -rf release/dist' EXIT
rm -rf release/dist
docker cp -q "$id:/home/cdsw/data-product-studio/hub-ui/dist" release/dist
docker run --rm -v "$root:/w" dps-test:local python scripts/make_zip.py
