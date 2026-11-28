"""Explicit background starts and read-only access to saved investigations."""

import asyncio
import logging

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from ..multi_game.service import failure_message
from .contracts import Scope, StartInsight
from .graph import InsightSettings, PROMPT, build_insight_graph
from .storage import InsightConflict

logger = logging.getLogger(__name__)


class InsightService:
    def __init__(self, store, tasks, *, model_call=None, settings=None, start_lock=None):
        self.store = store
        self.tasks = tasks
        self.model_call = model_call
        self.settings = settings
        self.active = {}
        self.start_lock = start_lock or asyncio.Lock()

    async def start(self, body):
        async with self.start_lock:
            scope = Scope.model_validate(body.model_dump(exclude={"request_id"})).model_dump()
            try:
                settings = self.settings or InsightSettings.from_env()
            except ValueError as exc:
                raise HTTPException(503, "The insight configuration is invalid. Check the INSIGHT settings before running again.") from exc
            prompt = await asyncio.to_thread(PROMPT.read_text, encoding="utf-8")
            try:
                row, created = await run_in_threadpool(self.store.start, scope, body.request_id, prompt, settings)
            except (InsightConflict, psycopg.errors.UniqueViolation, psycopg.errors.SerializationFailure) as exc:
                raise HTTPException(409, str(exc) if isinstance(exc, InsightConflict) else "An analysis is already starting. Open the saved responses or try again.") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            if created:
                task = asyncio.create_task(self._run(row["id"], settings))
                self.active[row["id"]] = task
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
                task.add_done_callback(lambda _: self.active.pop(row["id"], None))
            return row

    async def _run(self, run_id, settings):
        async def progress(state):
            await run_in_threadpool(self.store.progress, run_id, state)

        try:
            await run_in_threadpool(self.store.status, run_id, "running")
            graph = build_insight_graph(store=self.store, model_call=self.model_call, settings=settings, progress=progress)
            async with asyncio.timeout(settings.run_timeout_seconds):
                result = await graph.ainvoke({"snapshot_id": run_id}, config={
                    "recursion_limit": settings.max_model_calls * 3 + 5,
                    "tags": ["analytics-insight", "workflow-v2"],
                    "metadata": {"insight_run_id": run_id, "thread_id": run_id}})
            await run_in_threadpool(self.store.complete, run_id, result)
        except asyncio.CancelledError:
            await run_in_threadpool(self.store.status, run_id, "interrupted", "Analysis stopped. Run again to start a new investigation.")
            raise
        except Exception as exc:
            logger.warning("Analytics investigation stopped (%s).", type(exc).__name__)
            message = "The investigation reached its time limit. Run again with a smaller selection." if isinstance(exc, TimeoutError) else (
                str(exc) if isinstance(exc, ValueError) else failure_message(exc, model=settings.model))
            await run_in_threadpool(self.store.status, run_id, "failed", message)


def create_insight_router():
    router = APIRouter(prefix="/api/analytics/insights", tags=["analytics coach"])

    @router.post("", status_code=202)
    async def start(body: StartInsight, request: Request):
        return await request.app.state.insights.start(body)

    @router.get("")
    async def history(request: Request, username: str = Query(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")):
        return await run_in_threadpool(request.app.state.insights.store.history, username.lower())

    @router.get("/availability")
    async def availability(request: Request, username: str = Query(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$"),
                           time_class: str | None = Query(default=None, max_length=40),
                           time_control: str | None = Query(default=None, max_length=100)):
        scope = Scope(username=username, time_class=time_class, time_control=time_control)
        return await run_in_threadpool(request.app.state.insights.store.availability, scope.model_dump())

    @router.get("/{run_id}")
    async def saved(run_id: str, request: Request, username: str = Query(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")):
        row = await run_in_threadpool(request.app.state.insights.store.get, run_id, username.lower())
        if row is None:
            raise HTTPException(404, "This insight is unavailable. It may have been cleared with its game analysis.")
        return row

    return router
