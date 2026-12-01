import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, UTC

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import __version__
from .api import errors as api_errors
from .api.errors import ApiError
from .api.paging import TotalCountMiddleware
from .api import annotation_routes, calendar_routes, search_routes, view_routes, auth_routes, classification_routes, config_routes, deps, export_routes, findings_routes, inventory_routes, metrics_routes, oidc_routes, policy_io_routes, policy_routes, report_routes, request_routes, security_routes, users_routes
from .config import Settings
from .context import AppContext
from .infra import ldap as directory
from .infra.repo import Repo
from .services import audit_export, audit_retention, auth, clusters, directory_sync, metrics, notifier, scheduler
from .services import engine as engine_mod

log = logging.getLogger("certrotate")


def create_app(settings=None, kube=None, ldap_factory=None, background=True, kube_factory=None, http=None, fetch=None, sleep=None, smtp_factory=None, s3_factory=None):
    settings = settings or Settings()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    repo = Repo(settings.data_dir, database_url=settings.database_url)
    counters = metrics.Counters()
    classification_routes.load_stored(repo, settings)
    manager = clusters.ClusterManager(settings, repo, kube_factory, kube, counters)
    manager.reload()
    note = notifier.Notifier(repo, counters, http, smtp_factory, settings.public_url)
    eng = engine_mod.Engine(repo, manager, settings, note, counters, sleep or time.sleep, fetch, http)
    sched = scheduler.Scheduler(repo.db)
    exporter = audit_export.AuditExporter(repo, s3_factory, http)
    ctx = AppContext(settings, repo, manager, eng, note, counters, exporter, sched, auth.Throttle(db=repo.db), ldap_factory or directory.default_factory)

    failing = set()

    def discovery_job():
        # Inventory and cluster clients live in each replica's memory, so this job runs on every replica.
        if repo.db.shared:
            manager.reload()
        failed = manager.refresh_all()
        now_failing = {c.id for c in failed}
        for c in failed:
            if c.id not in failing and sched.leader:
                note.emit("discovery_failed", {"cluster": c.name, "cluster_id": c.id, "detail": c.error})
        failing.clear()
        failing.update(now_failing)

    def report_job():
        cfg = repo.kv_get("report_schedule", {}) or {}
        now = datetime.now(UTC)
        key = now.strftime("%Y-%m")
        if not cfg.get("enabled") or repo.kv_get("report_last") == key or now.day < cfg["day_of_month"] or now.hour < cfg["hour"]:
            return
        ch = repo.entity_get("channel", cfg["channel_id"])
        if not ch:
            return
        from .api.inventory_routes import all_records
        from .services import dashboard, reports
        records = all_records(ctx)
        stats = dashboard.compute(records, repo.audit_read(2000))
        pdf = reports.summary_pdf(stats, records, cfg.get("lang", "tr"))
        csv = reports.inventory_csv(records).encode()
        note.send_mail_with_attachment(ch, [x.strip() for x in cfg["recipients"].split(",") if x.strip()], "CertRotate " + key, "Aylık sertifika raporu ekte." if cfg.get("lang") == "tr" else "Monthly certificate report attached.",
                                       [("summary.pdf", pdf, "application/pdf"), ("inventory.csv", csv, "text/csv")])
        repo.kv_set("report_last", key)

    sched.add("discovery", settings.discovery_interval, discovery_job, everywhere=True)
    sched.add("engine", settings.engine_interval, eng.tick)
    sched.add("expiry-notifications", 300, lambda: note.scan_expiry(manager))
    sched.add("audit-export", 300, exporter.export_pending)
    sched.add("audit-retention", 3600, lambda: audit_retention.prune(repo, settings))
    sched.add("monthly-report", 3600, report_job)
    if settings.ldap_resync_interval > 0:
        sched.add("directory-resync", settings.ldap_resync_interval, lambda: directory_sync.resync(ctx))
    if settings.backup_dir and not settings.database_url:
        from .tools import backup as backup_tool
        sched.add("backup", settings.backup_interval, lambda: backup_tool.create(settings.data_dir, settings.backup_dir, settings.backup_keep))

    @asynccontextmanager
    async def lifespan(app):
        if background:
            sched.start()
        yield
        sched.shutdown()

    docs = os.environ.get("ENABLE_API_DOCS", "").lower() in ("1", "true")
    app = FastAPI(title="CertRotate", version=__version__, lifespan=lifespan, docs_url="/api/docs" if docs else None, redoc_url=None, openapi_url="/api/openapi.json" if docs else None)
    app.state.ctx = ctx
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type", "X-CertRotate-CSRF"], expose_headers=["X-Total-Count"])

    app.add_middleware(TotalCountMiddleware)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        if not request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-cache"
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
        return resp

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/ready")
    def ready():
        try:
            repo.db.one("SELECT 1 AS x")
        except Exception:
            raise ApiError(503, "system.db_unavailable", "database unavailable")
        return {"status": "ready"}

    @app.get("/metrics", dependencies=[Depends(deps.metrics_ok)])
    def prometheus():
        return Response(generate_latest(metrics.registry_for(manager, repo, counters)), media_type=CONTENT_TYPE_LATEST)

    @app.get("/.well-known/acme-challenge/{token}")
    def acme_challenge(token: str):
        v = repo.kv_get(f"acme-token:{token}")
        if not v:
            raise ApiError(404, "acme.unknown_challenge", "unknown challenge")
        return Response(v["value"], media_type="text/plain")

    api_errors.install(app)
    for r in (auth_routes.router, security_routes.router, oidc_routes.router, annotation_routes.router, calendar_routes.router, search_routes.router, view_routes.router, export_routes.router, findings_routes.router, metrics_routes.router, inventory_routes.router, request_routes.router, policy_io_routes.router, policy_routes.router, config_routes.router, report_routes.router, classification_routes.router, users_routes.router):
        app.include_router(r)

    if settings.frontend_dir and os.path.isdir(settings.frontend_dir):
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    return app


def app_factory():
    return create_app()
