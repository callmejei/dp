#!/bin/bash
# Single-node HDFS: name node and data node in one container.
set -e
[ -d /data/name/current ] || hdfs namenode -format -nonInteractive >/dev/null 2>&1
hdfs --daemon start datanode
(
  until hdfs dfs -mkdir -p /dps/artifacts/prod 2>/dev/null; do sleep 2; done
  hdfs dfs -chown -R dagster:users /dps
  hdfs dfs -touchz /ready
) &
exec hdfs namenode
