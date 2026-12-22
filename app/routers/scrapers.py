"""Bader scrapers — background runs, live SSE log streams, start/stop.

Named scrapers (cadet-quali, cadet-event, medical, ...) each have their
own state slot and can run in parallel.  Upload jobs each get a unique UUID
job_id so any number can run simultaneously (subject to the RAM guard).
"""

import asyncio
import json
import logging
import os
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta

from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.config import SCHEDULER_ENABLED
from core.db import get_db, get_or_create_user
from core.scheduler import scheduler
from core.security import require_staff
from database.database import SessionLocal, engine
from database.models import AttachmentCheckQual, ScraperRun, ScraperSchedule
from routers.cadets import invalidate_cadet_caches
from routers.stats import save_snapshot
from scripts.scraper_calls import (
    absence_scraper,
    cadet_event_scraper,
    info_and_quali_scraper,
    medical_scraper,
    upload_qualifications_scraper,
)
from scripts.staff_scraper import staff_scraper

logger = logging.getLogger(__name__)

router = APIRouter()

# A run is killed when it stops making *progress*, not on total runtime: a full
# cadet-quali sweep of a large squadron legitimately runs past any fixed
# wall-clock cap (it was being killed mid-save after the scrape had finished and
# reported as a timeout), while a wedged Bader page goes quiet straight away.
SCRAPER_IDLE_TIMEOUT_SECONDS = 300
# Backstop for a run that keeps logging but never finishes.
SCRAPER_MAX_RUNTIME_SECONDS = 3 * 60 * 60
WATCHDOG_POLL_SECONDS = 15

# Each named scraper drives its own Chromium. On a small node (oracle2, where
# the API lands when home is down, has one core) several at once starve each
# other and Bader page loads time out - which scraper failed depended on what
# else happened to be running. So a run waits for a slot: about one per two
# cores, so one at a time on oracle2 and six on home.
BROWSER_SLOTS = max(1, (os.cpu_count() or 1) // 2)
_browser_slots = threading.BoundedSemaphore(BROWSER_SLOTS)
SLOT_POLL_SECONDS = 5


def _wait_for_browser_slot(state: dict, stop_event: threading.Event) -> bool:
    """Take a browser slot, waiting for one if they're all in use. False if
    the run was stopped while it waited (it then holds no slot)."""
    if _browser_slots.acquire(blocking=False):
        return True
    with state["lock"]:
        state["messages"].append(json.dumps({
            "type": "info", "value": "Waiting for another scraper to finish",
        }))
    while not _browser_slots.acquire(timeout=SLOT_POLL_SECONDS):
        if stop_event.is_set():
            return False
    return True
RUN_LOG_RETENTION_DAYS = 7

# ── Per-scraper state for the named scrapers ──────────────────────────────────────────────

NAMED_SCRAPERS = ["cadet-quali", "cadet-event", "medical", "staff", "absences"]

SCRAPER_FUNCS = {
    "cadet-quali": info_and_quali_scraper,
    "cadet-event": cadet_event_scraper,
    "medical":     medical_scraper,
    "staff":       staff_scraper,
    "absences":    absence_scraper,
}

named_scraper_states: dict = {
    name: {
        "messages":    [],
        "lock":        threading.Lock(),
        "running":     False,
        "started_by":  None,
        "stop_event":  threading.Event(),
        "stop_reason": None,
        "run_id":      0,
        "context":     None,
    }
    for name in NAMED_SCRAPERS
}

# ── Per-job upload state ────────────────────────────────────────────────────────────────

upload_jobs: dict[str, dict] = {}
upload_jobs_lock = threading.Lock()


def start_watchdog(state: dict, label: str, on_timeout, is_current=None) -> None:
    """Watch a running scraper and trip `on_timeout` when it stalls.

    Progress is measured by the run appending to its own log, so a scrape that
    is slow but alive keeps itself alive. `is_current` guards against a stale
    watchdog from a previous run of the same slot killing the current one.
    """
    def watch():
        started = last_progress = time.monotonic()
        seen = len(state["messages"])
        while True:
            time.sleep(WATCHDOG_POLL_SECONDS)
            if not state["running"] or (is_current and not is_current()):
                return
            now = time.monotonic()
            if len(state["messages"]) != seen:
                seen = len(state["messages"])
                last_progress = now
            idle = now - last_progress
            if idle >= SCRAPER_IDLE_TIMEOUT_SECONDS or now - started >= SCRAPER_MAX_RUNTIME_SECONDS:
                # Killing a run is otherwise invisible outside the SSE log, which
                # makes "Scraper timed out." impossible to chase in the API logs.
                logger.warning(
                    f"watchdog killed {label} after {now - started:.0f}s "
                    f"({idle:.0f}s since its last log line)",
                )
                on_timeout()
                return

    threading.Thread(target=watch, daemon=True).start()


def create_upload_job(started_by: str) -> tuple[str, dict]:
    from scripts.scraper_utils import check_ram_ok
    ram_ok, available_mb = check_ram_ok()
    if not ram_ok:
        raise HTTPException(
            status_code=503,
            detail=f"Server RAM too low ({available_mb:.0f} MB available, need 500 MB). Try again shortly.",
        )
    job_id = uuid.uuid4().hex[:8]
    state = {
        "job_id":     job_id,
        "messages":   [],
        "lock":       threading.Lock(),
        "running":    True,
        "started_by": started_by,
        "stop_event": threading.Event(),
        "context":    None,
        "started_at": datetime.now(),
        "finished_at": None,
    }
    with upload_jobs_lock:
        upload_jobs[job_id] = state
    return job_id, state


def run_upload_job(job_id: str, user_id: int, user_email: str, assessment_ids: list[int]):
    state = upload_jobs[job_id]
    db = Session(engine)
    stop_event = state["stop_event"]
    success = False

    def on_context_ready(ctx):
        state["context"] = ctx

    def on_timeout():
        stop_event.set()
        ctx = state.get("context")
        if ctx:
            try:
                ctx.close()
            except Exception:
                pass

    start_watchdog(state, f"upload-qualifications job {job_id}", on_timeout)

    try:
        upload_qualifications_scraper(
            state["messages"],
            state["lock"],
            user_id,
            db,
            stop_event,
            assessment_ids=assessment_ids,
            on_context_ready=on_context_ready,
        )

        with state["lock"]:
            if stop_event.is_set():
                state["messages"].append(json.dumps({"type": "error", "value": "Scraper timed out."}))
            else:
                # A failed qualification doesn't stop the others, so the job
                # still finishes — but it isn't recorded as a clean run.
                state["messages"].append(json.dumps({"type": "status", "value": "done"}))
                success = not _logged_error(state["messages"], 0)
    except Exception as e:
        logger.error(f"upload job {job_id} crashed:\n" + traceback.format_exc())
        with state["lock"]:
            state["messages"].append(json.dumps({"type": "error", "value": f"Crash: {type(e).__name__}: {str(e)}"}))
    finally:
        try:
            run_db = Session(engine)
            run_db.add(ScraperRun(
                scraper_id="upload-qualifications",
                ran_at=datetime.now(),
                success=success,
                ran_by=user_email,
                logs=_format_run_logs(state["messages"]),
            ))
            run_db.commit()
            run_db.close()
        except Exception as rec_err:
            logger.error(f"could not record scraper run: {rec_err}")
        db.close()
        state["running"] = False
        state["context"] = None
        state["finished_at"] = datetime.now()


def _logged_error(messages: list[str], since: int) -> bool:
    """Whether the run appended an "error" line after index ``since``.

    The scrapers catch their own failures and report them in the log rather
    than raising, so returning normally doesn't mean the run worked — without
    this a crashed scrape was followed by "done" (the UI flipped its ✗ back to
    ✓) and recorded as a success."""
    return any((safe_parse(m) or {}).get("type") == "error" for m in messages[since:])


def _quit_context(state: dict):
    ctx = state.get("context")
    if ctx:
        try:
            ctx.close()
        except Exception:
            pass
        state["context"] = None


def _save_stats_snapshot(db: Session):
    try:
        save_snapshot(db)
    except Exception as snap_err:
        db.rollback()
        logger.error(f"stats snapshot failed: {snap_err}")


def run_named_scraper_task(name: str, scraper_func, user_id: int, user_email: str) -> bool:
    """Run one claimed named scraper to the end. True only if it finished
    cleanly: not stopped, timed out, crashed or reporting an error."""
    state = named_scraper_states[name]
    db = Session(engine)
    stop_event = state["stop_event"]
    stop_event.clear()
    state["stop_reason"] = None
    state["run_id"] += 1
    run_id = state["run_id"]
    state["context"] = None
    success = False

    def on_context_ready(ctx):
        state["context"] = ctx

    def on_timeout():
        state["stop_reason"] = state["stop_reason"] or "timeout"
        stop_event.set()
        _quit_context(state)

    def append_stop_outcome():
        if state["stop_reason"] == "manual":
            state["messages"].append(json.dumps({"type": "status", "value": "stopped"}))
        else:
            state["messages"].append(json.dumps({"type": "error", "value": "Scraper timed out."}))

    started_at = len(state["messages"])
    has_slot = False
    try:
        has_slot = _wait_for_browser_slot(state, stop_event)
        if has_slot:
            # Only once it has a slot: time spent queueing isn't a stall.
            start_watchdog(state, name, on_timeout, is_current=lambda: state["run_id"] == run_id)
            scraper_func(state["messages"], state["lock"], user_id, db, stop_event, on_context_ready=on_context_ready)

        with state["lock"]:
            if stop_event.is_set():
                append_stop_outcome()
            elif _logged_error(state["messages"], started_at):
                pass  # the scraper already reported why; leave its error last
            else:
                if name == "cadet-quali":
                    _save_stats_snapshot(db)
                invalidate_cadet_caches()
                state["messages"].append(json.dumps({"type": "status", "value": "done"}))
                success = True
    except Exception as e:
        with state["lock"]:
            if stop_event.is_set():
                append_stop_outcome()
            else:
                state["messages"].append(json.dumps({"type": "error", "value": f"Crash: {str(e)}"}))
    finally:
        if has_slot:
            _browser_slots.release()
        state["context"] = None
        if state["stop_reason"] != "manual":
            try:
                run_db = Session(engine)
                run_db.add(ScraperRun(
                    scraper_id=name,
                    ran_at=datetime.now(),
                    success=success,
                    ran_by=user_email,
                    logs=_format_run_logs(state["messages"]),
                ))
                run_db.commit()
                run_db.close()
            except Exception as rec_err:
                logger.error(f"could not record scraper run: {rec_err}")
        db.close()
        state["running"] = False
        state["started_by"] = None
    return success


# ── Endpoints ─────────────────────────────────────────────────────────────────────────────

@router.get("/run-scraper/{name}")
def start_scraper(
    name: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    user = get_or_create_user(db, idinfo)

    if not user.bader_credentials:
        raise HTTPException(status_code=400, detail="Bader credentials not saved. Please go to Settings first.")

    if name not in SCRAPER_FUNCS:
        raise HTTPException(status_code=404, detail="Scraper not found")

    # RAM guard for named scrapers too
    from scripts.scraper_utils import check_ram_ok
    ram_ok, available_mb = check_ram_ok()
    if not ram_ok:
        raise HTTPException(
            status_code=503,
            detail=f"Server RAM too low ({available_mb:.0f} MB available, need 500 MB). Try again shortly.",
        )

    state = named_scraper_states[name]
    with state["lock"]:
        if state["running"]:
            raise HTTPException(status_code=400, detail="Scraper already running")
        state["running"] = True
        state["started_by"] = idinfo.get("email")
        state["messages"].clear()
        state["messages"].append(json.dumps({
            "type": "status", "value": "running",
            "started_by": state["started_by"], "scraper_name": name,
        }))

    background_tasks.add_task(
        run_named_scraper_task, name, SCRAPER_FUNCS[name], user.id, idinfo.get("email", "")
    )
    return {"status": "started"}


@router.post("/stop-scraper/{name}")
def stop_scraper(name: str, idinfo: dict = Depends(require_staff)):
    if name not in named_scraper_states:
        raise HTTPException(status_code=404, detail="Unknown scraper")
    state = named_scraper_states[name]
    if not state["running"]:
        raise HTTPException(status_code=400, detail="Scraper is not running")
    state["stop_reason"] = "manual"
    state["stop_event"].set()
    _quit_context(state)
    with state["lock"]:
        state["messages"].append(json.dumps({"type": "warning", "value": "[STOPPED] Scraper was manually stopped."}))
    return {"status": "stopping"}


def safe_parse(m: str) -> dict | None:
    try:
        return json.loads(m) if m else None
    except json.JSONDecodeError:
        return None


def _format_run_logs(messages: list[str]) -> str:
    lines = []
    for m in messages:
        parsed = safe_parse(m)
        if parsed is None:
            lines.append(str(m))
            continue
        value = parsed.get("value", "")
        level = parsed.get("type", "info")
        lines.append(f"[{level.upper()}] {value}" if level not in ("info", "log") else str(value))
    return "\n".join(lines)


@router.get("/scraper-stream/{name}")
async def named_scraper_stream(
    name: str,
    # A dependency, not a call in the body: the check can go to Google, and this
    # handler runs on the event loop, where that would stall every other request.
    idinfo: dict = Depends(require_staff),
):
    if name not in named_scraper_states:
        raise HTTPException(status_code=404, detail="Unknown scraper")

    state = named_scraper_states[name]

    async def event_generator():
        # Copy under the lock, yield outside it: a generator paused at a yield
        # while holding this threading.Lock deadlocks the event loop as soon as
        # a second viewer asks for it, and the scraper with it.
        with state["lock"]:
            backlog = list(state["messages"])
            if state["running"] and state["started_by"]:
                backlog.insert(0, json.dumps({'type': 'status', 'value': 'running', 'started_by': state['started_by'], 'scraper_name': name}))
            last_idx = len(state["messages"])
        for msg in backlog:
            yield f"data: {msg}\n\n"

        while True:
            await asyncio.sleep(0.5)
            with state["lock"]:
                # A new run clears the log. Start again from its first line, or
                # a page left open shows nothing until it outgrows the last run.
                last_idx = 0 if last_idx > len(state["messages"]) else last_idx
                new_msgs = state["messages"][last_idx:]
            for msg in new_msgs:
                yield f"data: {msg}\n\n"
            last_idx += len(new_msgs)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.get("/upload-stream/{job_id}")
async def upload_stream(
    job_id: str,
    # A dependency, not a call in the body: the check can go to Google, and this
    # handler runs on the event loop, where that would stall every other request.
    idinfo: dict = Depends(require_staff),
):
    with upload_jobs_lock:
        state = upload_jobs.get(job_id)
    if not state:
        raise HTTPException(status_code=404, detail="Upload job not found")

    async def event_generator():
        # Never yield while holding the lock; see named_scraper_stream.
        with state["lock"]:
            backlog = list(state["messages"])
        last_idx = len(backlog)
        for msg in backlog:
            yield f"data: {msg}\n\n"

        while True:
            await asyncio.sleep(0.5)
            with state["lock"]:
                new_msgs = state["messages"][last_idx:]
            for msg in new_msgs:
                yield f"data: {msg}\n\n"
            last_idx += len(new_msgs)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.get("/upload-jobs")
def get_upload_jobs(idinfo: dict = Depends(require_staff)):
    with upload_jobs_lock:
        jobs = list(upload_jobs.values())
    return [
        {
            "job_id":      j["job_id"],
            "running":     j["running"],
            "started_by":  j["started_by"],
            "started_at":  j["started_at"].isoformat() if j["started_at"] else None,
            "finished_at": j["finished_at"].isoformat() if j["finished_at"] else None,
        }
        for j in jobs
    ]


@router.post("/stop-upload/{job_id}")
def stop_upload_job(job_id: str, idinfo: dict = Depends(require_staff)):
    with upload_jobs_lock:
        state = upload_jobs.get(job_id)
    if not state:
        raise HTTPException(status_code=404, detail="Upload job not found")
    if not state["running"]:
        raise HTTPException(status_code=400, detail="Upload job is not running")
    state["stop_event"].set()
    _quit_context(state)
    return {"status": "stopping"}


@router.get("/scraper-host")
def scraper_host(idinfo: dict = Depends(require_staff)):
    """Which node this pod runs on. The API fails over to oracle2 when home is
    down, and oracle2 has one core, so scrapers there run one at a time and
    slowly; the scraper page warns while we're there. NODE_NAME comes from the downward API
    (deploy/base/api.yaml); unset locally, which reads as "not Oracle"."""
    node = os.environ.get("NODE_NAME", "")
    return {"node": node or None, "on_oracle": node.startswith("oracle")}


@router.get("/scrapers-running")
def scrapers_running(idinfo: dict = Depends(require_staff)):
    with upload_jobs_lock:
        jobs_snapshot = list(upload_jobs.values())
    return {
        **{
            name: {"running": state["running"], "started_by": state["started_by"]}
            for name, state in named_scraper_states.items()
        },
        "upload_jobs": [
            {
                "job_id":     j["job_id"],
                "running":    j["running"],
                "started_by": j["started_by"],
            }
            for j in jobs_snapshot
        ],
    }


@router.get("/scraper-last-runs")
def scraper_last_runs(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    result = {}
    # vp-sync is imported, not run here, but its card shows a last run too.
    for name in [*NAMED_SCRAPERS, "vp-sync"]:
        run = (
            db.query(ScraperRun)
            .filter(ScraperRun.scraper_id == name)
            .order_by(ScraperRun.ran_at.desc())
            .first()
        )
        result[name] = {
            "id":      run.id if run else None,
            "ran_at":  run.ran_at.isoformat() if run else None,
            "success": run.success if run else None,
            "ran_by":  run.ran_by if run else None,
        }
    return result


@router.get("/scraper-runs")
def scraper_runs(
    limit: int = 30,
    scraper_id: str | None = None,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    q = db.query(ScraperRun).order_by(ScraperRun.ran_at.desc())
    if scraper_id:
        q = q.filter(ScraperRun.scraper_id == scraper_id)
    runs = q.limit(min(limit, 100)).all()
    return [
        {
            "id":         r.id,
            "scraper_id": r.scraper_id,
            "ran_at":     r.ran_at.isoformat(),
            "success":    r.success,
            "ran_by":     r.ran_by,
        }
        for r in runs
    ]


@router.get("/scraper-runs/{run_id}")
def scraper_run_detail(
    run_id: int,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    run = db.query(ScraperRun).filter(ScraperRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Run not found.")
    return {
        "id":         run.id,
        "scraper_id": run.scraper_id,
        "ran_at":     run.ran_at.isoformat(),
        "success":    run.success,
        "ran_by":     run.ran_by,
        "logs":       run.logs or "",
    }


def cleanup_old_run_logs():
    cutoff = datetime.now() - timedelta(days=RUN_LOG_RETENTION_DAYS)
    db = Session(engine)
    try:
        deleted = (
            db.query(ScraperRun)
            .filter(ScraperRun.ran_at < cutoff)
            .delete(synchronize_session=False)
        )
        db.commit()
        if deleted:
            logger.info(f"run-log cleanup purged {deleted} run record(s) older than {RUN_LOG_RETENTION_DAYS} days")
    except Exception as e:
        db.rollback()
        logger.error(f"run-log cleanup failed: {e}")
    finally:
        db.close()


# ── Schedules ──────────────────────────────────────────────────────────────────

VALID_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _claim(name: str, started_by: str) -> bool:
    """Mark a named scraper as running, unless it already is."""
    state = named_scraper_states[name]
    with state["lock"]:
        if state["running"]:
            return False
        state["running"] = True
        state["started_by"] = started_by
        state["messages"].clear()
        state["messages"].append(json.dumps({
            "type": "status", "value": "running",
            "started_by": started_by, "scraper_name": name,
        }))
        return True


def _run_scheduled_scraper(name: str):
    db = SessionLocal()
    try:
        sched = db.query(ScraperSchedule).filter(ScraperSchedule.scraper_id == name).first()
        if not sched or not sched.enabled or not sched.user:
            return
        if not sched.user.bader_credentials:
            logger.warning(f"scheduled {name}: {sched.user.email} has no Bader credentials saved, skipping")
            return
        user_id, email = sched.user.id, sched.user.email
    finally:
        db.close()

    if not _claim(name, f"schedule ({email})"):
        logger.warning(f"scheduled {name}: already running, skipping")
        return
    run_named_scraper_task(name, SCRAPER_FUNCS[name], user_id, email)


# How often a job waiting on someone else's run checks whether it has finished.
WAIT_POLL_SECONDS = 30


def run_scraper_and_wait(name: str, user_id: int, email: str, started_by: str) -> bool:
    """Run a named scraper in this thread and say whether it worked, for a job
    that needs fresh data before it carries on (the parade report).

    If someone else's run is already going, wait for it instead of skipping:
    it is scraping the same pages, so its result is as fresh as ours would be.
    That run is judged by the run record it leaves behind.
    """
    if _claim(name, started_by):
        return run_named_scraper_task(name, SCRAPER_FUNCS[name], user_id, email)

    waiting_since = datetime.now()
    deadline = time.monotonic() + SCRAPER_MAX_RUNTIME_SECONDS
    while named_scraper_states[name]["running"]:
        if time.monotonic() > deadline:
            logger.warning(f"{started_by}: {name} still running after the maximum runtime, giving up")
            return False
        time.sleep(WAIT_POLL_SECONDS)
    db = SessionLocal()
    try:
        last = (
            db.query(ScraperRun)
            .filter(ScraperRun.scraper_id == name, ScraperRun.ran_at >= waiting_since)
            .order_by(ScraperRun.ran_at.desc())
            .first()
        )
        # No record means it was stopped by hand, which leaves none.
        return bool(last and last.success)
    finally:
        db.close()


def register_schedule_jobs():
    """Sync the scheduler's scraper jobs with the ScraperSchedule rows.

    Idempotent: called at startup (core/jobs.py) and after every schedule
    edit. A process without the scheduler has nothing to sync.
    """
    if not SCHEDULER_ENABLED:
        return
    db = SessionLocal()
    try:
        schedules = {s.scraper_id: s for s in db.query(ScraperSchedule).all()}
        for name in NAMED_SCRAPERS:
            job_id = f"scraper-sched-{name}"
            sched = schedules.get(name)
            if sched and sched.enabled and sched.days_of_week:
                scheduler.add_job(
                    _run_scheduled_scraper,
                    CronTrigger(
                        day_of_week=sched.days_of_week,
                        hour=sched.hour,
                        minute=sched.minute,
                        timezone="Europe/London",
                    ),
                    args=[name],
                    id=job_id,
                    replace_existing=True,
                )
            else:
                try:
                    scheduler.remove_job(job_id)
                except Exception:
                    pass
    finally:
        db.close()


def _schedule_json(name: str, sched: ScraperSchedule | None) -> dict:
    return {
        "enabled":    sched.enabled if sched else False,
        "days":       sched.days_of_week.split(",") if sched and sched.days_of_week else [],
        "hour":       sched.hour if sched else 22,
        "minute":     sched.minute if sched else 0,
        "runs_as":    sched.user.email if sched and sched.user else None,
        "updated_by": sched.updated_by if sched else None,
        "updated_at": sched.updated_at.isoformat() if sched and sched.updated_at else None,
    }


@router.get("/scraper-schedules")
def get_scraper_schedules(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    schedules = {s.scraper_id: s for s in db.query(ScraperSchedule).all()}
    return {name: _schedule_json(name, schedules.get(name)) for name in NAMED_SCRAPERS}


class SchedulePut(BaseModel):
    enabled: bool
    days: list[str]
    hour: int
    minute: int


@router.put("/scraper-schedules/{name}")
def put_scraper_schedule(
    name: str,
    body: SchedulePut,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    if name not in NAMED_SCRAPERS:
        raise HTTPException(status_code=404, detail="Unknown scraper")

    days = [d for d in body.days if d in VALID_DAYS]
    if body.enabled and not days:
        raise HTTPException(status_code=400, detail="Pick at least one day of the week")
    if not (0 <= body.hour <= 23 and 0 <= body.minute <= 59):
        raise HTTPException(status_code=400, detail="Invalid time")

    user = get_or_create_user(db, idinfo)
    if body.enabled and not user.bader_credentials:
        raise HTTPException(
            status_code=400,
            detail="Scheduled runs use your Bader credentials — save them in Settings first.",
        )

    sched = db.query(ScraperSchedule).filter(ScraperSchedule.scraper_id == name).first()
    if not sched:
        sched = ScraperSchedule(scraper_id=name)
        db.add(sched)

    sched.enabled = body.enabled
    sched.days_of_week = ",".join(d for d in VALID_DAYS if d in days)
    sched.hour = body.hour
    sched.minute = body.minute
    sched.user_id = user.id
    sched.updated_by = user.email
    sched.updated_at = datetime.now()
    db.commit()
    db.refresh(sched)

    register_schedule_jobs()
    return _schedule_json(name, sched)


# ─── Attachment-check qualifications ──────────────────────────────────────────
# The cadet-quali scraper checks each of these (exact Bader qual names) for a
# proof attachment and flags cadets missing one.

@router.get("/attachment-check-quals")
def get_attachment_check_quals(
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    return {"quals": [q.qual_name for q in db.query(AttachmentCheckQual).order_by(AttachmentCheckQual.qual_name).all()]}


class AttachmentCheckQualsPut(BaseModel):
    quals: list[str]


@router.put("/attachment-check-quals")
def put_attachment_check_quals(
    body: AttachmentCheckQualsPut,
    db: Session = Depends(get_db),
    idinfo: dict = Depends(require_staff),
):
    # Whole-list replace — dedupe (case-insensitive) trimmed non-empty names.
    seen = {}
    for name in body.quals:
        name = name.strip()
        if name and name.casefold() not in seen:
            seen[name.casefold()] = name

    db.query(AttachmentCheckQual).delete()
    for name in seen.values():
        db.add(AttachmentCheckQual(qual_name=name))
    db.commit()

    return {"quals": sorted(seen.values())}
