"""Admin-only routes: lore upload, and the gated Grafana proxy."""
import logging

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from gateway.config import settings
from gateway.middleware.auth import CurrentUser
from gateway.middleware.rbac import require_tier
from gateway.models.admin import LoreUpload, LoreUploaded
from gateway.services.knowledge_client import upload_lore

logger = logging.getLogger(__name__)

# Every route here is admin-only, declared once on the router rather than per
# route: a new route added below cannot forget the guard.
router = APIRouter(dependencies=[Depends(require_tier("admin"))])


@router.post("/lore", response_model=LoreUploaded)
async def add_lore(
    payload: LoreUpload,
    current_user: CurrentUser = Depends(require_tier("admin")),
) -> dict:
    """Add one passage to the lore library.

    upload_lore is an MCP tool with no authorisation of its own, so this route is
    the only thing standing between the open tool and the library.
    """
    try:
        await upload_lore(
            text=payload.text,
            genre=payload.genre,
            document_name=payload.document_name,
            tier_required=payload.tier_required,
        )
    except Exception:
        logger.exception("Lore upload failed for document %s", payload.document_name)
        raise HTTPException(status_code=502, detail="The lore library is temporarily unavailable.")

    logger.info("lore uploaded document=%s genre=%s by=%s",
                payload.document_name, payload.genre, current_user.id)
    return {"document_name": payload.document_name, "genre": payload.genre,
            "tier_required": payload.tier_required}


# ---------- Grafana proxy ----------

# Headers that belong to one hop and must not be copied across a proxy (RFC 9110).
# transfer-encoding especially: we re-frame the body ourselves.
_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
}

# Created once and reused: a streamed response outlives the handler, so the client
# cannot be closed by an `async with` around the request.
_grafana: httpx.AsyncClient | None = None


def _client() -> httpx.AsyncClient:
    global _grafana
    if _grafana is None:
        _grafana = httpx.AsyncClient(base_url=settings.GRAFANA_URL, timeout=30.0)
    return _grafana


async def close_grafana_client() -> None:
    """Called from the app's lifespan, so sockets are not left open on shutdown."""
    global _grafana
    if _grafana is not None:
        await _grafana.aclose()
        _grafana = None


# include_in_schema=False: this is iframe plumbing, not client API. FastAPI
# derives one operation id for the whole api_route from route.methods, which is
# an unordered set, so the suffix was chosen afresh on every boot and three
# restarts gave _options, _get and _post in turn -- every regeneration of
# schema.d.ts carried a spurious diff. An explicit operation_id cannot fix it:
# OpenAPI requires unique ids and one value would be repeated across all four
# methods. Nothing generates a client for this route, so it leaves the schema.
@router.api_route(
    "/grafana/{path:path}",
    methods=["GET", "POST", "HEAD", "OPTIONS"],
    include_in_schema=False,
)
async def grafana_proxy(path: str, request: Request) -> StreamingResponse:
    """Serve Grafana through an admin-gated path, so it is never reachable directly.

    Grafana runs with serve_from_sub_path=true, which means it expects its own
    sub-path on every incoming request. The browser asks Next for
    /api/admin/grafana/..., Next's rewrite strips /api before the gateway sees it,
    so the prefix is put back here -- otherwise Grafana answers 404 for its own
    assets and the iframe renders an empty page.

    The session cookie is deliberately not forwarded. Grafana has no use for it
    (it is configured for anonymous Viewer access) and it is a WhimsyWrite
    credential, which has no business leaving the gateway.
    """
    upstream = f"{settings.GRAFANA_SUBPATH}/{path}"

    headers = {
        k: v for k, v in request.headers.items()
        if k.lower() not in _HOP_BY_HOP and k.lower() not in {"host", "cookie"}
    }

    req = _client().build_request(
        request.method,
        upstream,
        headers=headers,
        params=request.query_params,
        content=request.stream(),
    )
    try:
        resp = await _client().send(req, stream=True)
    except httpx.RequestError:
        logger.exception("Grafana proxy could not reach %s", upstream)
        raise HTTPException(status_code=502, detail="The dashboard is temporarily unavailable.")

    # aiter_raw passes the body through exactly as it arrived, so content-encoding
    # and content-length stay truthful; decoding here would make them lie.
    out = {k: v for k, v in resp.headers.items() if k.lower() not in _HOP_BY_HOP}
    return StreamingResponse(
        resp.aiter_raw(),
        status_code=resp.status_code,
        headers=out,
        background=BackgroundTask(resp.aclose),
    )
