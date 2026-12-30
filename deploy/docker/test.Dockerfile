# Python packages for linting and tests. The code is mounted at /w, not copied.
FROM python:3.12-slim
COPY backend/requirements-dev.lock /tmp/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements-dev.lock
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /w
