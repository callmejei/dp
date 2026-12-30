"""dps-worker: background jobs, schedules, and a small health page on the CML port."""

import json
import logging
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dps.core.db import check_revision, make_sessions
from dps.core.jobs import Worker, remove_old
from dps.core.settings import Settings
from dps.domain import assets, enrichment, requests


def handlers(sessions, settings: Settings) -> dict:
    return {
        "scan_source": lambda p, job: assets.scan_source(sessions, settings, p["source_id"]),
        "scan_all": lambda p, job: scan_all(sessions),
        "ingest_artifacts": lambda p, job: assets.ingest_artifacts(sessions, settings),
        "enrich": lambda p, job: enrichment.enrich(sessions, settings, p, job.created_by),
        "enrich_product": lambda p, job: enrichment.enrich_product(sessions, settings, p, job.created_by),
        "portal_submit": lambda p, job: requests.submit_item(sessions, settings, p, job),
        "portal_poll": lambda p, job: requests.poll(sessions, settings),
        "remove_old_jobs": lambda p, job: remove_old(sessions),
    }


def scan_all(sessions) -> dict:
    from sqlalchemy import select

    from dps.core.jobs import enqueue
    from dps.core.models import Source

    with sessions() as s, s.begin():
        ids = s.scalars(select(Source.id)).all()
        for source_id in ids:
            enqueue(s, "scan_source", {"source_id": source_id}, "system")
    return {"sources": len(ids)}


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"service": "dps-worker", "status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    sessions = make_sessions(settings.database_url.get_secret_value())
    check_revision(sessions)
    port = int(os.environ.get("DPS_PORT") or os.environ["CDSW_APP_PORT"])
    server = ThreadingHTTPServer((os.environ.get("DPS_BIND_HOST") or "127.0.0.1", port), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    schedules = {
        "ingest_artifacts": settings.artifact_poll_seconds,
        "portal_poll": settings.portal_poll_seconds,
        "scan_all": settings.source_scan_seconds,
        "remove_old_jobs": 86400,
    }
    worker = Worker(sessions, handlers(sessions, settings), schedules, settings.worker_concurrency)
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: worker.stopping.set())
    logging.getLogger("dps.worker").info("worker started")
    worker.run()


if __name__ == "__main__":
    main()
