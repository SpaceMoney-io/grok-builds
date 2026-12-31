"""HTTP API, MCP endpoint, optional bridge routes, and the admin/technician UI."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from enterprise_librarian.library import AccessError, Library
from enterprise_librarian.mcp_server import handle_rpc
from enterprise_librarian.redaction import redact_pii
from enterprise_librarian.samples import (
    BMC_PSU,
    REDFISH_DIMM,
    SEL_DIMM,
    SEL_PSU,
    SMART_DRIVE,
    SYSLOG_DIMM,
)
from enterprise_librarian.settings import Settings

STATIC = Path(__file__).resolve().parent / "static"
SAMPLES = {
    "sel-dimm": SEL_DIMM,
    "sel-psu": SEL_PSU,
    "bmc-psu": BMC_PSU,
    "syslog-dimm": SYSLOG_DIMM,
    "redfish-dimm": REDFISH_DIMM,
    "smart-drive": SMART_DRIVE,
}


def create_app(settings: Settings, grok=None, library: Library | None = None) -> FastAPI:
    app = FastAPI(title="Enterprise Librarian", version="0.1.0")
    if library is None:
        library = Library(settings, grok)
    app.state.library = library
    app.state.settings = settings
    if settings.bridge_enabled:
        _mount_bridge(app, library, settings)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health() -> dict:
        return {
            "ok": True,
            "grok_configured": settings.grok_configured,
            "bridge_enabled": settings.bridge_enabled,
            "model": settings.xai_model,
            "endpoint": f"{settings.xai_base_url}/responses",
            "project_id": settings.project_id,
            "org": settings.org,
        }

    @app.get("/api/samples/{name}")
    def sample(name: str, request: Request):
        _actor(request)
        if name not in SAMPLES:
            raise AccessError("not_found", "No such sample.", 404)
        return {"name": name, "text": SAMPLES[name]}

    @app.post("/api/ask")
    async def ask(request: Request):
        body = await request.json()
        actor = _actor(request, body)
        sharing = request.headers.get("x-sharing", "PROJECT")
        result = library.ask(actor, str(body.get("question") or ""), sharing=sharing)
        return result

    @app.post("/api/logs")
    async def logs(request: Request):
        body = await request.json()
        actor = _actor(request, body)
        result = library.analyze_logs(actor, str(body.get("text") or ""))
        result["sharing"] = library._label_sharing(request.headers.get("x-sharing", "PROJECT"))
        result = library._apply_caps(result)
        library._audit(actor, "datacenter", str(body.get("text") or "")[:500], result)
        return result

    @app.get("/api/documents")
    def list_documents(request: Request):
        actor = _actor(request)
        library.require(actor, "list")
        return {"documents": library.documents()}

    @app.post("/api/documents")
    async def upload(
        request: Request,
        file: UploadFile = File(...),
        title: str = Form(...),
        revision: str = Form(...),
        doc_type: str = Form("manual"),
        confidentiality: str = Form("internal"),
    ):
        actor = _actor(request)
        library.require(actor, "upload")
        suffix = Path(file.filename or "upload.bin").suffix.lower()
        if suffix not in {".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp"}:
            raise AccessError("invalid_envelope", "Upload a PDF, DOCX, or image.", 400)
        dest = settings.data_dir / "uploads"
        dest.mkdir(exist_ok=True)
        target = dest / f"upload{suffix}"
        target.write_bytes(await file.read())
        doc_id = library.ingest_path(
            target,
            title=title,
            revision=revision,
            doc_type=doc_type,
            confidentiality=confidentiality,
        )
        return {"id": doc_id, "documents": library.documents()}

    @app.patch("/api/documents/{doc_id}")
    async def relabel(doc_id: str, request: Request):
        actor = _actor(request)
        library.require(actor, "confidentiality")
        body = await request.json()
        library.set_confidentiality(doc_id, str(body.get("confidentiality") or ""))
        return {"ok": True}

    @app.get("/api/documents/{doc_id}/original")
    def original(doc_id: str, request: Request):
        actor = _actor(request)
        data, media, filename = library.original_bytes(actor, doc_id)
        return Response(content=data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/api/review")
    def review(request: Request):
        actor = _actor(request)
        library.require(actor, "review")
        return library.review_queue()

    @app.post("/api/components/{component_id}/verify")
    async def verify(component_id: str, request: Request):
        actor = _actor(request)
        library.require(actor, "review")
        body = await request.json()
        return library.verify_component(component_id, body)

    @app.post("/api/members")
    async def add_member(request: Request):
        actor = _actor(request)
        library.require(actor, "members")
        body = await request.json()
        library.add_member(
            str(body["id"]),
            str(body.get("kind") or "bot"),
            str(body.get("role") or "visitor"),
            body.get("owner_id"),
            body.get("public_key"),
        )
        return {"ok": True}

    @app.post("/api/members/{member_id}/revoke")
    def revoke(member_id: str, request: Request):
        actor = _actor(request)
        library.require(actor, "members")
        library.revoke_member(member_id)
        return {"ok": True}

    @app.get("/api/audit")
    def audit(request: Request):
        actor = _actor(request)
        library.require(actor, "audit")
        return {"audit": library.audit_log()}

    @app.post("/mcp")
    async def mcp(request: Request):
        body = await request.json()
        headers = {key.lower(): value for key, value in request.headers.items()}
        reply = handle_rpc(library, body, headers)
        if reply is None:
            return Response(status_code=202)
        return reply

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(AccessError)
    async def access_error(_, exc: AccessError):
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": redact_pii(str(exc.message))}})

    return app


def _actor(request: Request, body: dict | None = None):
    library: Library = request.app.state.library
    auth = request.headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else None
    body = body or {}
    return library.resolve_actor(
        bearer=bearer,
        member_id=request.headers.get("x-member-id"),
        bot_id=request.headers.get("x-bot-id") or body.get("caller_bot_id"),
        owner_id=request.headers.get("x-owner-id") or body.get("owner_id"),
    )


def _mount_bridge(app: FastAPI, library: Library, settings: Settings) -> None:
    from bridge.adapter import BridgeAdapter

    adapter = BridgeAdapter(library=library, org=settings.org)
    app.state.bridge = adapter

    @app.get("/v1/manifest")
    def manifest():
        return adapter.manifest()

    @app.post("/v1/calls")
    async def calls(request: Request):
        raw = await request.body()
        if len(raw) > 1_000_000:
            return JSONResponse(status_code=400, content={"error": "bad_request"})
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return JSONResponse(status_code=400, content={"error": "bad_request"})
        return adapter.handle(payload)

    @app.get("/v1/blobs/{digest:path}")
    def blob(digest: str):
        body = adapter.read_blob(digest)
        if body is None:
            return JSONResponse(status_code=404, content={"error": "bad_request"})
        return Response(
            content=body,
            media_type="application/octet-stream",
            headers={"x-content-digest": digest},
        )
