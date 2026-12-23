"""App entrypoint — wires up middleware, background jobs, and the routers.

Endpoint logic lives in routers/, shared helpers in core/, scheduled work in
core/jobs.py.
"""

import logging
import re
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import text

from core import leader, usage
from core.body_limit import BodyLimitMiddleware
from core.config import CORS_ORIGIN_REGEX, CORS_ORIGINS, IS_PROD, SCHEDULER_ENABLED
from core.jobs import register_jobs
from core.logging import configure_logging
from core.ratelimit import limiter
from core.scheduler import scheduler
from core.security import require_user
from database.database import engine
from routers import (
    access,
    activity_logs,
    appointments,
    assessment_drafts,
    assessments,
    assistant,
    attendance,
    backups,
    badges,
    cadets,
    catalogue,
    chat,
    check_ins,
    classification_day,
    committee,
    discipline,
    drill,
    events,
    flying,
    form_generators,
    gallery,
    inspection_audit,
    inspections,
    leaving,
    nco_appraisals,
    nco_chart,
    nco_comments,
    nco_holidays,
    nco_staff_notes,
    newsletters,
    oc,
    parade_reports,
    portal,
    programme,
    programme_builder,
    programme_record,
    push,
    recruits,
    reference,
    scrapers,
    session_planner,
    session_plans,
    settings,
    staff_compliance,
    stats,
    stores,
    stores_scan,
    texts,
    theory,
    training,
    volunteer_portal,
    website_people,
)
from routers import usage as usage_router

configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema is managed exclusively by Alembic migrations, run before the app
    # starts (deploy job / compose step), never by create_all here.
    usage.start_flusher()
    if SCHEDULER_ENABLED:
        register_jobs(scheduler)
        # Jobs run only in the process holding the leader lock, so a rolling
        # deploy never has two schedulers going at once. Scraper schedules are
        # re-read on takeover, in case the old process saw an edit this one missed.
        leader.start(scheduler, on_acquire=scrapers.register_schedule_jobs)
    else:
        logger.info("background scheduler disabled on this replica")
    yield
    usage.stop_flusher()
    leader.stop()
    if scheduler.running:
        scheduler.shutdown()


# The API is published to the public internet over Tailscale Funnel, so in prod
# the interactive docs would hand any passer-by a full route and schema
# inventory. They stay on in dev, where they're genuinely useful.
app = FastAPI(
    lifespan=lifespan,
    docs_url=None if IS_PROD else "/docs",
    redoc_url=None if IS_PROD else "/redoc",
    openapi_url=None if IS_PROD else "/openapi.json",
)

# Per-caller rate limiting. SlowAPIMiddleware applies the default limit to every
# route; the tight per-endpoint limits live on the handlers themselves.
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

# No request body over 60 MB, cut off as it streams in rather than after
# Starlette has spooled a whole upload to disk (core/body_limit.py). Added
# before CORS so CORS wraps it and a browser can read the 413.
app.add_middleware(BodyLimitMiddleware)

# Compress larger JSON payloads (cadet lists, stats, stores) — the home link is
# the bottleneck, so shrinking the body cuts transfer time noticeably.
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Allow the Next.js frontends to talk to us (origins come from config/env).
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    allow_credentials=True,
)

# Counts each successful call against its route template (/cadets/{cin}, not
# /cadets/123) and caller, for GET /usage. Registered before log_requests, so it
# sits inside it and a counting failure can never hide a request from the log.
@app.middleware("http")
async def count_usage(request: Request, call_next):
    caller = usage.start_request()
    response = await call_next(request)
    route = getattr(request.scope.get("route"), "path", None)
    # Unmatched paths (scanners, typos) and failed calls aren't feature use.
    if route and route not in usage.SKIP_ROUTES and request.method != "OPTIONS" and response.status_code < 400:
        # In memory only; usage.flush() writes the counts in the background.
        usage.record(request.method, route, caller.get("email", ""))
    return response


_QUIET_PATHS = {"/ping", "/healthz", "/readyz"}
# A recruit's joining-form link is its own credential: never write it to the log.
_SECRET_IN_PATH = re.compile(r"^(/recruit-form/)[^/]+")


def _loggable(path: str) -> str:
    return _SECRET_IN_PATH.sub(r"\1…", path)


# Outermost middleware: one line per request with status and timing, and the
# traceback of anything that blows up, so a failing page shows up in the pod log.
@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("%s %s crashed after %.0fms", request.method, _loggable(request.url.path),
                         (time.perf_counter() - start) * 1000)
        raise
    if request.url.path not in _QUIET_PATHS:
        ms = (time.perf_counter() - start) * 1000
        level = logging.WARNING if response.status_code >= 400 else logging.INFO
        logger.log(level, "%s %s -> %d in %.0fms", request.method, _loggable(request.url.path),
                   response.status_code, ms)
    return response


# ── Probes ────────────────────────────────────────────────────────────────────
# /ping and /healthz answer as soon as the process is up (liveness). /readyz
# also checks the database, so the container is only reported healthy once the
# app can actually serve. /health is the authenticated check the SMS site uses to
# confirm its token is accepted.


@app.get("/ping", include_in_schema=False)
def ping():
    """Unauthenticated liveness probe — polled by the frontends' API-down overlay."""
    return {"ok": True}


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


@app.get("/readyz", include_in_schema=False)
def readyz(response: Response):
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # pragma: no cover - exercised against a real DB
        logger.warning(f"readiness check failed: {e}")
        response.status_code = 503
        return {"ok": False, "database": "unreachable"}
    return {"ok": True, "database": "ok"}


@app.get("/health")
def health_check(idinfo: dict = Depends(require_user)):
    return {"ok": True, "email": idinfo["email"]}


# portal must come before cadets so /cadets/me isn't swallowed by /cadets/{cin}
app.include_router(staff_compliance.router)
app.include_router(access.router)
app.include_router(portal.router)
app.include_router(activity_logs.router)
app.include_router(theory.router)
app.include_router(drill.router)
app.include_router(check_ins.router)
app.include_router(cadets.router)
app.include_router(inspections.router)
app.include_router(assessment_drafts.router)
app.include_router(inspection_audit.router)
app.include_router(scrapers.router)
app.include_router(volunteer_portal.router)
app.include_router(settings.router)
app.include_router(form_generators.router)
app.include_router(events.router)
app.include_router(flying.router)
app.include_router(programme.router)
app.include_router(programme_record.router)
app.include_router(programme_builder.router)
app.include_router(training.router)
app.include_router(newsletters.router)
app.include_router(gallery.router)
app.include_router(website_people.router)
app.include_router(assessments.router)
app.include_router(stats.router)
app.include_router(stores.router)
app.include_router(stores_scan.router)
app.include_router(badges.router)
app.include_router(texts.router)
app.include_router(backups.router)
app.include_router(committee.router)
app.include_router(oc.router)
app.include_router(session_plans.router)
app.include_router(session_planner.router)
app.include_router(nco_holidays.router)
app.include_router(nco_appraisals.router)
app.include_router(nco_comments.router)
app.include_router(nco_staff_notes.router)
app.include_router(discipline.router)
app.include_router(attendance.router)
app.include_router(parade_reports.router)
app.include_router(leaving.router)
app.include_router(nco_chart.router)
app.include_router(appointments.router)
app.include_router(classification_day.router)
app.include_router(recruits.router)
app.include_router(reference.router)
app.include_router(catalogue.router)
app.include_router(chat.router)
app.include_router(assistant.router)
app.include_router(usage_router.router)
app.include_router(push.router)
