"""POST /api/v1/memory/search — hybrid retrieval endpoint.

Thin adapter: validate the request DTO, dispatch to the service layer,
return the envelope verbatim. ``request_id`` is generated inside the
:class:`SearchManager` (uniform for OSS + cloud); we trust that value
on the way out.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from everos.component.request_context import request_context
from everos.core.observability.logging import get_logger
from everos.core.observability.timing import elapsed_ms, timing_start
from everos.entrypoints.api.utils import extract_request_id
from everos.memory.search import FilterError, SearchRequest, SearchResponse
from everos.service import search

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])
logger = get_logger(__name__)


@router.post("/search", response_model=SearchResponse)
async def post_search(req: SearchRequest, request: Request) -> SearchResponse:
    """Hybrid retrieval across the configured memory backends."""
    request_id = extract_request_id(request)
    start = timing_start()
    try:
        with request_context(request_id, owner_id=req.owner_id):
            response = await search(req)
    except FilterError as exc:
        logger.info(
            "【接口耗时-记忆搜索】",
            request_id=request_id,
            owner_type=req.owner_type,
            owner_id=req.owner_id,
            app_id=req.app_id,
            project_id=req.project_id,
            method=req.method,
            top_k=req.top_k,
            duration_ms=elapsed_ms(start),
            success=False,
            error_type=type(exc).__name__,
        )
        # Filter-DSL violations surface as 422 with the compile message
        # (mirrors /get's contract).
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.info(
            "【接口耗时-记忆搜索】",
            request_id=request_id,
            owner_type=req.owner_type,
            owner_id=req.owner_id,
            app_id=req.app_id,
            project_id=req.project_id,
            method=req.method,
            top_k=req.top_k,
            duration_ms=elapsed_ms(start),
            success=False,
            error_type=type(exc).__name__,
        )
        raise
    data = response.data
    logger.info(
        "【接口耗时-记忆搜索】",
        request_id=request_id,
        owner_type=req.owner_type,
        owner_id=req.owner_id,
        app_id=req.app_id,
        project_id=req.project_id,
        method=req.method,
        top_k=req.top_k,
        episode_count=len(data.episodes),
        profile_count=len(data.profiles),
        agent_case_count=len(data.agent_cases),
        agent_skill_count=len(data.agent_skills),
        duration_ms=elapsed_ms(start),
        success=True,
    )
    return response
