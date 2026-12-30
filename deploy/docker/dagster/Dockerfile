FROM apache/hadoop:3.4.1 AS hadoop
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends default-jre-headless && rm -rf /var/lib/apt/lists/*
COPY --from=hadoop /opt/hadoop/bin /opt/hadoop/bin
COPY --from=hadoop /opt/hadoop/libexec /opt/hadoop/libexec
COPY --from=hadoop /opt/hadoop/etc /opt/hadoop/etc
COPY --from=hadoop /opt/hadoop/share/hadoop/common /opt/hadoop/share/hadoop/common
COPY --from=hadoop /opt/hadoop/share/hadoop/hdfs /opt/hadoop/share/hadoop/hdfs
RUN mkdir -p /opt/hadoop/share/hadoop/yarn /opt/hadoop/share/hadoop/mapreduce # the hdfs script checks for these
COPY deploy/docker/hdfs/core-site.xml /opt/hadoop/etc/hadoop/
COPY deploy/docker/dagster/requirements.lock /tmp/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock
RUN useradd --create-home dagster && mkdir /dagster && chown dagster /dagster
ENV JAVA_HOME=/usr/lib/jvm/default-java PATH=/opt/hadoop/bin:$PATH DAGSTER_HOME=/dagster \
    PYTHONPATH=/app DBT_PROJECT_DIR=/app/banking_customer DBT_SEND_ANONYMOUS_USAGE_STATS=false DAGSTER_IS_DEV_CLI=1
COPY samples/dagster integrations /app/
COPY --chown=dagster samples/banking_customer /app/banking_customer
RUN printf 'telemetry:\n  enabled: false\n' > /dagster/dagster.yaml
USER dagster
WORKDIR /app
CMD ["dagster", "dev", "-h", "0.0.0.0", "-p", "3000", "-m", "banking_pipeline"]
