"""Background jobs stored in PostgreSQL. Handlers must be safe to run twice."""

import logging
import threading
import time
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy import delete, func, or_, select, text, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from dps.core.db import utcnow
from dps.core.models import Job, Schedule

log = logging.getLogger("dps.jobs")
LEASE = timedelta(minutes=2)
SCHEDULER_LOCK = 7203461
AI_KINDS = ("enrich", "enrich_product")
WIDE = 40  # columns; a wider table needs many LLM calls


class PermanentError(Exception):
    """Trying again would not help. The message is shown to users."""


def enqueue(s: Session, kind: str, payload: dict, by: str, dedupe: str | None = None, **options) -> str:
    """Adds a job, or returns the one already waiting for the same work."""
    key = dedupe or f"{kind}:{sorted(payload.items())}"
    active = select(Job.id).where(Job.dedupe_key == key, Job.status.in_(["QUEUED", "RUNNING"]))
    for _ in range(3):
        if found := s.scalar(active):
            return found
        values = {"kind": kind, "payload": payload, "dedupe_key": key, "created_by": by, **options}
        added = s.scalar(insert(Job).values(**values).on_conflict_do_nothing().returning(Job.id))
        if added:
            return added
    raise RuntimeError(f"could not queue {kind}")


def slot_filter(slot: int):
    """Slow AI work must not block the rest: slot 0 never runs AI, and slot 1 never takes a wide table."""
    if slot == 0:
        return Job.kind.not_in(AI_KINDS)
    if slot == 1:
        return func.coalesce(Job.payload["columns"].as_integer(), 0) <= WIDE
    return true()


def claim(sessions: sessionmaker[Session], slot: int = 2) -> Job | None:
    now = utcnow()
    with sessions() as s, s.begin():
        job = s.scalar(
            select(Job)
            .where(
                or_(
                    (Job.status == "QUEUED") & (Job.run_after <= now),
                    (Job.status == "RUNNING") & (Job.lease_until < now),
                ),
                slot_filter(slot),
            )
            .order_by(Job.run_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not job:
            return None
        if job.attempts >= job.max_attempts:  # its worker died every time
            job.status, job.finished_at, job.error = "FAILED", now, "The worker stopped before this finished."
            return None
        job.status, job.attempts, job.lease_until = "RUNNING", job.attempts + 1, now + LEASE
        return job


def run_job(sessions: sessionmaker[Session], handlers: dict[str, Callable], job: Job) -> None:
    mine = (Job.id == job.id) & (Job.status == "RUNNING") & (Job.attempts == job.attempts)
    done = threading.Event()

    def renew():
        while not done.wait(LEASE.total_seconds() / 3):
            try:
                with sessions() as s, s.begin():
                    s.execute(update(Job).where(mine).values(lease_until=utcnow() + LEASE))
            except Exception:
                log.exception("could not renew job %s", job.id)

    threading.Thread(target=renew, daemon=True).start()
    try:
        result = handlers[job.kind](job.payload, job) or {}
        values = {"status": "DONE", "result": result, "error": None, "finished_at": utcnow()}
    except Exception as exc:
        final = isinstance(exc, PermanentError) or job.attempts >= job.max_attempts
        message = str(exc) if isinstance(exc, PermanentError) else f"{type(exc).__name__}: {exc}"
        log.warning("job %s %s failed, attempt %d: %s", job.kind, job.id, job.attempts, type(exc).__name__)
        values = {"error": message[:1000]}
        if final:
            values |= {"status": "FAILED", "finished_at": utcnow()}
        else:
            values |= {"status": "QUEUED", "run_after": utcnow() + timedelta(seconds=min(600, 5 * 3**job.attempts))}
    finally:
        done.set()
    with sessions() as s, s.begin():
        # If the lease was lost, another worker owns the job and this result is ignored.
        s.execute(update(Job).where(mine).values(**values))


def run_schedules(sessions: sessionmaker[Session], schedules: dict[str, int]) -> None:
    """Queues recurring jobs. The lock keeps two overlapping workers from both doing it."""
    with sessions() as s, s.begin():
        if not s.scalar(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": SCHEDULER_LOCK}):
            return
        now = utcnow()
        s.merge(Schedule(name="worker_alive", last_run_at=now))
        for name, seconds in schedules.items():
            row = s.get(Schedule, name)
            if row and now - row.last_run_at < timedelta(seconds=seconds):
                continue
            s.merge(Schedule(name=name, last_run_at=now))
            enqueue(s, name, {}, "system", dedupe=name)


class Worker:
    def __init__(self, sessions, handlers: dict[str, Callable], schedules: dict[str, int], concurrency: int):
        self.sessions, self.handlers, self.schedules = sessions, handlers, schedules
        self.concurrency = concurrency
        self.stopping = threading.Event()

    def _loop(self, slot: int):
        while not self.stopping.is_set():
            try:
                job = claim(self.sessions, slot)
                if job:
                    run_job(self.sessions, self.handlers, job)
                    continue
            except Exception:
                log.exception("worker loop error")
                time.sleep(3)
            self.stopping.wait(1)

    def run(self):
        threads = [threading.Thread(target=self._loop, args=(i,), daemon=True) for i in range(self.concurrency)]
        for t in threads:
            t.start()
        while not self.stopping.is_set():
            try:
                run_schedules(self.sessions, self.schedules)
            except Exception:
                log.exception("scheduler error")
            self.stopping.wait(5)
        for t in threads:
            t.join(timeout=20)


def remove_old(sessions: sessionmaker[Session], days: int = 14) -> dict:
    """Finished jobs are only useful for a while; recurring ones would otherwise fill the table."""
    old = (Job.status == "DONE") & (Job.finished_at < utcnow() - timedelta(days=days))
    with sessions() as s, s.begin():
        return {"removed": s.execute(delete(Job).where(old)).rowcount}


def progress(s: Session, keys: list[str]) -> dict:
    """How far the newest job of each key is, and how many AI jobs of other people come first."""
    latest: dict[str, Job] = {}
    for j in s.scalars(select(Job).where(Job.dedupe_key.in_(keys)).order_by(Job.created_at)):
        latest[j.dedupe_key] = j
    active = [j for j in latest.values() if j.status in ("QUEUED", "RUNNING")]
    ahead = 0
    if active and all(j.status == "QUEUED" for j in active):
        others = (Job.kind.in_(AI_KINDS), Job.status.in_(["QUEUED", "RUNNING"]), Job.dedupe_key.not_in(keys))
        first = min(j.run_after for j in active)
        ahead = s.scalar(select(func.count()).where(*others, or_(Job.status == "RUNNING", Job.run_after <= first)))
    return {
        "running": len(active),
        "total": len(latest),
        "ahead": ahead,
        "errors": sorted({j.error for j in latest.values() if j.status == "FAILED" and j.error}),
    }


def queue_summary(s: Session) -> dict:
    counts = dict(s.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    oldest = s.scalar(select(func.min(Job.run_after)).where(Job.status == "QUEUED"))
    alive = s.get(Schedule, "worker_alive")
    return {"counts": counts, "oldest_waiting": oldest, "worker_seen_at": alive.last_run_at if alive else None}
