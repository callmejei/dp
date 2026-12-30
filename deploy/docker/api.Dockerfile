# Slow layers first, so that a code change rebuilds in seconds.
FROM apache/hadoop:3.4.1 AS hadoop
FROM python:3.12-slim AS base
RUN useradd --uid 8536 --create-home cdsw
WORKDIR /home/cdsw/data-product-studio
COPY backend/requirements.lock backend/
RUN pip install --no-cache-dir --require-hashes --only-binary=:all: -r backend/requirements.lock

# In the office the HDFS command line comes from the CML runtime. Here it has to be added.
FROM base AS worker-base
RUN apt-get update && apt-get install -y --no-install-recommends default-jre-headless && rm -rf /var/lib/apt/lists/*
COPY --from=hadoop /opt/hadoop/bin /opt/hadoop/bin
COPY --from=hadoop /opt/hadoop/libexec /opt/hadoop/libexec
COPY --from=hadoop /opt/hadoop/etc /opt/hadoop/etc
COPY --from=hadoop /opt/hadoop/share/hadoop/common /opt/hadoop/share/hadoop/common
COPY --from=hadoop /opt/hadoop/share/hadoop/hdfs /opt/hadoop/share/hadoop/hdfs
RUN mkdir -p /opt/hadoop/share/hadoop/yarn /opt/hadoop/share/hadoop/mapreduce # the hdfs script checks for these
COPY deploy/docker/hdfs/core-site.xml /opt/hadoop/etc/hadoop/
ENV JAVA_HOME=/usr/lib/jvm/default-java PATH=/opt/hadoop/bin:$PATH

FROM base AS code
COPY VERSION ./
COPY backend/alembic.ini backend/
COPY backend/migrations backend/migrations
COPY scripts scripts
COPY deploy/cml deploy/cml
COPY backend/dps backend/dps

# CML starts scripts from the project home folder.
FROM worker-base AS worker
COPY --from=code /home/cdsw/data-product-studio /home/cdsw/data-product-studio
USER cdsw
WORKDIR /home/cdsw
CMD ["python", "data-product-studio/deploy/cml/worker.py"]

FROM code AS api
USER cdsw
WORKDIR /home/cdsw
CMD ["python", "data-product-studio/deploy/cml/api.py"]
