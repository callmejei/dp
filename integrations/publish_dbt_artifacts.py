"""Publishes one dbt run to HDFS for the Data Product Studio.

Copy this single file into the Dagster project. It needs only Python and the `hdfs` command.
Call publish() after `dbt build` and `dbt docs generate`, or run it from the command line:

    python publish_dbt_artifacts.py --target target --root /dps/artifacts --environment prod \
        --project banking_customer --source-key trino-main

Copy run_results.json aside straight after `dbt build` and pass it with --run-results, because
`dbt docs generate` overwrites it.
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

SAFE = re.compile(r"[A-Za-z0-9_-]{1,100}")


def publish(target, root, environment, project, source_key, run_id=None, run_results=None, git_commit="", hdfs="hdfs"):
    now = datetime.now(UTC)
    run_id = run_id or now.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:8]
    for value in (environment, project, run_id):
        if not SAFE.fullmatch(value):
            raise ValueError(f"unsafe name: {value!r}")

    def dfs(*args):
        subprocess.run([hdfs, "dfs", *args], check=True)  # noqa: S603

    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / run_id
        folder.mkdir()
        files = {}
        sources = {name: Path(target) / name for name in ("manifest.json", "catalog.json")}
        sources["run_results.json"] = Path(run_results) if run_results else Path(target) / "run_results.json"
        for name, path in sources.items():
            if path.is_file():
                shutil.copy(path, folder / name)
                raw = path.read_bytes()
                files[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
        if "manifest.json" not in files:
            raise FileNotFoundError("manifest.json was not found in the dbt target folder")
        metadata = {
            "contract_version": "1.0",
            "project": project,
            "environment": environment,
            "run_id": run_id,
            "source_key": source_key,
            "generated_at": now.isoformat(),
            "git_commit": git_commit,
            "files": files,
        }
        (folder / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")

        incoming = f"{root}/{environment}/_incoming"
        final = f"{root}/{environment}/{project}"
        dfs("-mkdir", "-p", incoming, final)
        dfs("-put", str(folder), incoming)
        dfs("-mv", f"{incoming}/{run_id}", f"{final}/{run_id}")
        dfs("-touchz", f"{final}/{run_id}/_SUCCESS")
    return run_id


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Publish dbt artifacts to HDFS")
    for name in ("target", "root", "environment", "project", "source-key"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--run-id")
    p.add_argument("--run-results")
    p.add_argument("--git-commit", default="")
    p.add_argument("--hdfs", default="hdfs")
    print("published", publish(**vars(p.parse_args())))
