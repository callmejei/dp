#!/bin/sh
# Rebuild the Python lock files. Run inside python:3.12-slim with the repository mounted at /w.
# CUTOFF keeps new releases out; move it forward on purpose, then review the difference.
set -e
CUTOFF=2026-10-01
pip install -q --root-user-action=ignore --disable-pip-version-check uv
for dir in /w/backend /w/hub-ui/gateway; do
  cd "$dir"
  for name in requirements requirements-dev; do
    uv pip compile -q --no-header --generate-hashes --exclude-newer "$CUTOFF" \
      --exclude-newer-package opentelemetry-api=2026-10-30 --exclude-newer-package certifi=2026-10-24 --exclude-newer-package pyasn1=2026-10-28 \
      --python-version 3.12 --python-platform x86_64-manylinux_2_28 "$name.in" -o "$name.lock"
  done
done
cd /w/deploy/docker/dagster
uv pip compile -q --no-header --generate-hashes --exclude-newer "$CUTOFF" \
  --exclude-newer-package dbt-trino=2026-10-27 \
  --python-version 3.12 --python-platform x86_64-manylinux_2_28 requirements.in -o requirements.lock
