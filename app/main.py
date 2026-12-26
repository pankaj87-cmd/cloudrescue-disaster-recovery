"""CloudRescue local dashboard and recovery API."""
from contextlib import asynccontextmanager
from pathlib import Path
import asyncio
import io
import os
import logging

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from xml.sax.saxutils import escape
from .engine import RecoveryEngine, RecoveryError

STATIC = Path(__file__).parent / "static"
logger = logging.getLogger(__name__)

class RecordInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)

class HealthInput(BaseModel):
    healthy: bool

class RecoveryInput(BaseModel):
    region: str

def create_app(data_dir=None, interval=None):
    data_dir = Path(data_dir or os.getenv("CLOUDRESCUE_DATA", "data"))
    interval = int(interval if interval is not None else os.getenv("CLOUDRESCUE_INTERVAL", "30"))
    backup_interval = int(os.getenv("CLOUDRESCUE_BACKUP_INTERVAL", "300"))
    if backup_interval < 1:
        raise ValueError("CLOUDRESCUE_BACKUP_INTERVAL must be positive.")
    if interval < 0:
        raise ValueError("CLOUDRESCUE_INTERVAL must be nonnegative.")

    @asynccontextmanager
    async def lifespan(app):
        app.state.engine = RecoveryEngine(data_dir)
        app.state.engine.check_health()
        def scheduled_run():
            engine = app.state.engine
            with engine.lock:
                try:
                    engine.check_health()
                    if engine.status()["available"]:
                        if engine.age(engine.state["last_backup"]) >= backup_interval:
                            engine.backup()
                        try:
                            engine.replicate(quiet=True)
                        except RecoveryError:
                            pass
                except Exception:
                    logger.exception("Scheduled recovery operation failed")

        async def scheduler():
            while True:
                await asyncio.sleep(interval)
                await asyncio.to_thread(scheduled_run)
        task = asyncio.create_task(scheduler()) if interval else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    app = FastAPI(title="CloudRescue", description="Local two-region disaster-recovery laboratory.", version="1.0.0", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(RecoveryError)
    async def recovery_error(request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.middleware("http")
    async def protect_local_writes(request: Request, call_next):
        # Reject cross-origin browser mutations (and non-JSON mutation submissions).
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            origin = request.headers.get("origin")
            if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
                return JSONResponse(status_code=403, content={"detail": "Cross-origin changes are not allowed."})
            if not request.headers.get("content-type", "").startswith("application/json"):
                return JSONResponse(status_code=415, content={"detail": "JSON request required."})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    def engine(request: Request):
        return request.app.state.engine

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    def status(request: Request):
        return engine(request).status()

    @app.get("/api/records")
    def records(request: Request):
        return engine(request).records()

    @app.post("/api/records", status_code=201)
    def add_record(body: RecordInput, request: Request):
        return engine(request).write_record(body.title)

    @app.post("/api/backups", status_code=201)
    def backup(request: Request):
        return engine(request).backup()

    @app.post("/api/backups/{backup_id}/restore")
    def restore(backup_id: str, request: Request):
        return engine(request).restore_drill(backup_id)

    @app.post("/api/backups/{backup_id}/recover")
    def emergency_recovery(backup_id: str, body: RecoveryInput, request: Request):
        return engine(request).recover_from_backup(backup_id, body.region)

    @app.get("/api/backups/{backup_id}/download")
    def download(backup_id: str, request: Request):
        _, path = engine(request).verify_backup(backup_id)
        return FileResponse(path, filename=f"cloudrescue-{backup_id}.sqlite3", media_type="application/octet-stream")

    @app.post("/api/replicate")
    def replicate(request: Request):
        return engine(request).replicate()

    @app.post("/api/regions/{region}/health")
    def health(region: str, body: HealthInput, request: Request):
        return engine(request).health(region, body.healthy)

    @app.post("/api/failback")
    def failback(request: Request):
        return engine(request).failback()

    @app.get("/api/report")
    def report(request: Request):
        state = engine(request).status()
        buffer = io.BytesIO()
        styles = getSampleStyleSheet()
        story = [Paragraph("CloudRescue | Disaster Recovery Report", styles["Title"]),
                 Paragraph("Local simulation — not live AWS infrastructure.", styles["Normal"]), Spacer(1, 15)]
        def heading(value):
            story.append(Paragraph(value, styles["Heading2"]))
        def table(rows, widths):
            data = [[Paragraph(escape(str(cell)), styles["BodyText"]) for cell in row] for row in rows]
            t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
            t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#dbeafe")),
                                   ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f8fafc")]),
                                   ("VALIGN",(0,0),(-1,-1),"TOP"),("BOTTOMPADDING",(0,0),(-1,-1),8)]))
            story.append(t)
        heading("Recovery posture")
        table([["Metric","Result"],["Active region",state["active"]],["Service available",state["available"]],
               ["RTO target (seconds)",state["rto_target_seconds"]],["RPO target (seconds)",state["rpo_target_seconds"]],
               ["Replication age (seconds; proxy)",state["replication_age_seconds"]],["Snapshots created",state["backup_count"]]], [205,290])
        heading("Region status")
        table([["Region","Status","Records"]]+[[r["id"],"Healthy" if r["healthy"] else "Unavailable",r["records"]] for r in state["regions"]], [150,190,155])
        heading("Recent recovery incidents")
        table([["Source","Destination","Elapsed (s)","Replication age (s)"]]+[[i["source"],i["destination"],i["recovery_time_seconds"],i["replication_age_seconds"]] for i in state["incidents"][:12]] or [], [125,125,115,130])
        if not state["incidents"]:
            story.append(Paragraph("No completed incident recorded.",styles["Normal"]))
        if state["incident"]:
            story.append(Paragraph("An incident is currently open.",styles["Normal"]))
        heading("Last isolated restore")
        drill = state["last_drill"]
        story.append(Paragraph(escape(f"Validated {drill['records']} records in {drill['duration_seconds']} s; SHA-256 verified." if drill else "No restore drill performed."), styles["Normal"]))
        heading("Recent audit events")
        table([["UTC time","Event"]]+[[e["time"],e["message"]] for e in state["events"][:25]], [165,330])
        doc = SimpleDocTemplate(buffer, rightMargin=48,leftMargin=48,topMargin=45,bottomMargin=45)
        doc.build(story)
        buffer.seek(0)
        return StreamingResponse(buffer, media_type="application/pdf", headers={"Content-Disposition":"attachment; filename=cloudrescue-report.pdf"})
    return app

app = create_app()
