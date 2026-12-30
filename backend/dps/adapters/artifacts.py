"""Where dbt artifacts are read from: HDFS in the office, HDFS or a folder locally."""

import logging
import re
import subprocess
import tempfile
import time
from pathlib import Path

from dps.core.settings import Settings

log = logging.getLogger("dps.artifacts")
SAFE_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")
TICKET_SECONDS = 4 * 3600


class ArtifactError(Exception):
    """The store could not be read. Trying again later may work."""


class LocalStore:
    def __init__(self, settings: Settings):
        self.root = Path(settings.artifact_root)
        self.max_bytes = settings.artifact_max_mb * 1024 * 1024

    def completed_runs(self, environment: str) -> list[tuple[str, str]]:
        found = (self.root / environment).glob("*/*/_SUCCESS")
        return _safe_pairs(p.as_posix() for p in found)

    def read(self, environment: str, project: str, run_id: str, name: str) -> bytes | None:
        path = self.root / environment / project / run_id / name
        if not path.is_file():
            return None
        if path.stat().st_size > self.max_bytes:
            raise ArtifactError(f"{name} is larger than the allowed size")
        return path.read_bytes()


class HdfsCliStore:
    """Uses `hdfs dfs`, with a Kerberos ticket renewed from a keytab when one is configured."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.artifact_root.rstrip("/")
        self.max_bytes = settings.artifact_max_mb * 1024 * 1024
        self._ticket_at = 0.0

    def _ticket(self) -> None:
        s = self.settings
        if not s.kerberos_keytab or time.monotonic() - self._ticket_at < TICKET_SECONDS and self._ticket_at:
            return
        done = subprocess.run(  # noqa: S603
            ["kinit", "-kt", s.kerberos_keytab, s.kerberos_principal],  # noqa: S607
            capture_output=True,
            timeout=60,
        )
        if done.returncode:
            raise ArtifactError("Kerberos sign-in with the keytab failed")
        self._ticket_at = time.monotonic()

    def _dfs(self, *args: str) -> subprocess.CompletedProcess:
        self._ticket()
        try:
            return subprocess.run(  # noqa: S603
                [self.settings.hdfs_command, "dfs", *args], capture_output=True, timeout=300
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ArtifactError(f"the hdfs command failed: {type(exc).__name__}") from exc

    def completed_runs(self, environment: str) -> list[tuple[str, str]]:
        done = self._dfs("-ls", "-C", f"{self.root}/{environment}/*/*/_SUCCESS")
        if done.returncode:
            if b"No such file or directory" in done.stderr:
                return []
            raise ArtifactError(f"HDFS could not be listed: {_last_line(done.stderr)}")
        # Hadoop may print log lines to standard output too, so only real paths are used.
        return _safe_pairs(x for x in done.stdout.decode().splitlines() if x.strip().endswith("/_SUCCESS"))

    def read(self, environment: str, project: str, run_id: str, name: str) -> bytes | None:
        path = f"{self.root}/{environment}/{project}/{run_id}/{name}"
        size = self._dfs("-stat", "%b", path)
        if size.returncode:
            if b"No such file or directory" in size.stderr:
                return None
            raise ArtifactError(f"HDFS could not be read: {_last_line(size.stderr)}")
        numbers = [x for x in size.stdout.decode().split("\n") if x.strip().isdigit()]
        if not numbers or int(numbers[-1]) > self.max_bytes:
            raise ArtifactError(f"{name} is larger than the allowed size")
        # Not -cat: log lines on standard output would damage the file.
        with tempfile.TemporaryDirectory() as folder:
            done = self._dfs("-get", path, f"{folder}/{name}")
            if done.returncode:
                raise ArtifactError(f"HDFS could not be read: {_last_line(done.stderr)}")
            return (Path(folder) / name).read_bytes()


def _last_line(raw: bytes) -> str:
    lines = [x for x in raw.decode(errors="replace").splitlines() if x.strip()]
    return lines[-1][:200] if lines else "no details"


def _safe_pairs(paths) -> list[tuple[str, str]]:
    pairs = []
    for path in paths:
        parts = path.strip().split("/")
        if len(parts) < 3 or not SAFE_NAME.fullmatch(parts[-3]) or not SAFE_NAME.fullmatch(parts[-2]):
            log.warning("ignored an artifact folder with an unsafe name")
            continue
        pairs.append((parts[-3], parts[-2]))
    return pairs


def make_store(settings: Settings):
    return {"hdfs_cli": HdfsCliStore, "local": LocalStore}[settings.artifact_store](settings)
