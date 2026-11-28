"""FastAPI router for Director Pipeline lifecycle endpoints."""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from fastapi import APIRouter, HTTPException, Request


def create_director_pipeline_router(
    *,
    init_pipeline: Callable[[], None],
    start_pipeline_payload: Callable[[dict], Awaitable[dict]],
    require_director_pipeline: Callable[[str], None],
    get_save_path: Callable[[], str],
) -> APIRouter:
    """Create the /api/v1/director/pipeline router with explicit dependencies."""
    router = APIRouter()

    @router.post("/api/v1/director/pipeline/start")
    async def director_pipeline_start(request: Request):
        """Start a Director pipeline (LLM planning -> image gen -> video gen)."""
        return await start_pipeline_payload(await request.json())

    @router.get("/api/v1/director/pipeline/{pid}")
    def director_pipeline_status(pid: str):
        """Get current pipeline status with rich progress info."""
        require_director_pipeline(pid)
        from services.director_pipeline import get_pipeline_status

        p = get_pipeline_status(pid, get_save_path())
        if not p:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        p.pop("params", None)
        for key in tuple(p):
            if str(key).startswith("_"):
                p.pop(key, None)
        p.pop("out_dir", None)
        return p

    @router.get("/api/v1/director/pipeline/{pid}/llm-drafts")
    def director_pipeline_drafts(pid: str):
        """Load full writer evidence only when requested, not on each status poll."""
        require_director_pipeline(pid)
        from services.director_pipeline import get_pipeline_drafts

        drafts = get_pipeline_drafts(pid, get_save_path())
        if drafts is None:
            raise HTTPException(404, "Pipeline not found")
        return {"drafts": drafts}

    @router.post("/api/v1/director/pipeline/{pid}/continue")
    async def director_pipeline_continue(pid: str, request: Request):
        """Resume a paused pipeline, optionally with updated clip plans."""
        require_director_pipeline(pid)
        init_pipeline()
        from services.director_pipeline import continue_pipeline

        body = await request.json() if request.headers.get("content-length", "0") != "0" else {}
        ok = continue_pipeline(pid, body or None)
        if not ok:
            raise HTTPException(status_code=400, detail="Pipeline is not paused")
        return {"status": "resumed"}

    @router.post("/api/v1/director/pipeline/{pid}/stop")
    def director_pipeline_stop(pid: str):
        """Cancel a running pipeline."""
        require_director_pipeline(pid)
        from services.director_pipeline import get_pipeline, stop_pipeline

        if stop_pipeline(pid):
            current = get_pipeline(pid) or {}
            return {
                "status": "cancelled",
                "cancelled": True,
                "persisted": current.get("_state_persisted", False),
            }
        current = get_pipeline(pid)
        if not current:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        return {"status": current.get("status", "unknown"), "cancelled": False}

    @router.post("/api/v1/director/pipeline/{pid}/resume")
    def director_pipeline_resume(pid: str):
        """Resume a crashed pipeline from its saved state."""
        require_director_pipeline(pid)
        init_pipeline()
        from services.director_pipeline import resume_pipeline

        ok, message = resume_pipeline(pid, get_save_path())
        if not ok:
            raise HTTPException(status_code=400, detail=message)
        return {"status": "resumed", "pipeline_id": pid}

    return router
