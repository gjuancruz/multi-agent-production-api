import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import date
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from langgraph.checkpoint.redis.aio import AsyncRedisSaver
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.graph import build_graph
from app.jobs import InvalidTransition, Jobs
from app.observability import tracing
from app.worker import work

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Text | None = None
    country: Text | None = None
    years: tuple[int, int] | None = None
    offline: bool = False
    commentary: bool = False
    load_run: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")

    @model_validator(mode="after")
    def check_input(self):
        if self.query is not None:
            if self.country is not None or self.years is not None:
                raise ValueError("Indicá una consulta de texto o un país con dos años.")
        elif self.country is None or self.years is None:
            raise ValueError("Indicá una consulta de texto o un país con dos años.")
        elif not 1960 <= min(self.years) < max(self.years) <= date.today().year:
            raise ValueError("Elegí dos años distintos desde 1960 hasta el año actual.")
        return self


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool = Field(strict=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv()
    redis_url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    concurrency = int(os.getenv("WORKER_CONCURRENCY", "5"))
    if not 1 <= concurrency <= 32:
        raise ValueError("WORKER_CONCURRENCY debe estar entre 1 y 32.")
    app.state.approval_token = os.getenv("APPROVAL_TOKEN", "").encode()

    async with AsyncExitStack() as resources:
        redis = await resources.enter_async_context(
            Redis.from_url(redis_url, decode_responses=True, socket_timeout=5)
        )
        await redis.ping()
        saver = await resources.enter_async_context(AsyncRedisSaver.from_conn_string(redis_url))
        await saver.asetup()
        tracer = await resources.enter_async_context(tracing())
        api_key = os.getenv("OPENAI_API_KEY")
        client = None
        if api_key:
            client = await resources.enter_async_context(
                AsyncOpenAI(api_key=api_key, timeout=40, max_retries=0)
            )
        app.state.commentary_enabled = client is not None and bool(app.state.approval_token)
        jobs = app.state.jobs = Jobs(redis)
        graph = build_graph(saver, client, model)
        await jobs.recover()
        stopping = asyncio.Event()
        async with asyncio.TaskGroup() as group:
            for _ in range(concurrency):
                group.create_task(work(jobs, graph, tracer, stopping))
            try:
                yield
            finally:
                stopping.set()


app = FastAPI(title="Comparación demográfica multi-agente", lifespan=lifespan)


@app.exception_handler(RedisError)
async def redis_unavailable(request: Request, exc: RedisError):
    return JSONResponse(status_code=503, content={"detail": "Redis no está disponible."})


@app.get("/health")
async def health(request: Request):
    await request.app.state.jobs.redis.ping()
    return {"status": "ok"}


@app.post("/tasks", status_code=202)
async def submit(task: TaskRequest, request: Request, response: Response):
    if task.commentary and not request.app.state.commentary_enabled:
        raise HTTPException(503, "La explicación requiere OPENAI_API_KEY y APPROVAL_TOKEN.")
    job = await request.app.state.jobs.enqueue(task.model_dump(mode="json"))
    location = f"/tasks/{job['job_id']}"
    response.headers["Location"] = location
    return {"job_id": job["job_id"], "status": job["status"], "status_url": location}


@app.get("/tasks/{job_id}")
async def status(job_id: UUID, request: Request):
    job = await request.app.state.jobs.get(str(job_id))
    if job is None:
        raise HTTPException(404, "La tarea no existe.")
    return {key: value for key, value in job.items() if key not in ("approval_id", "decision")}


@app.post("/tasks/{job_id}/approve", status_code=202)
async def approve(
    job_id: UUID, decision: Decision, request: Request,
    authorization: Annotated[str, Header()] = "",
):
    expected = request.app.state.approval_token
    scheme, _, provided = authorization.partition(" ")
    if not expected or scheme.lower() != "bearer" or not compare_digest(provided.encode(), expected):
        raise HTTPException(401, "Se requiere un token de aprobación válido.", {"WWW-Authenticate": "Bearer"})
    try:
        job = await request.app.state.jobs.change(
            str(job_id), "AWAITING_APPROVAL", "PENDING",
            requeue=True, decision=decision.approved, approval=None,
        )
    except KeyError as exc:
        raise HTTPException(404, "La tarea no existe.") from exc
    except InvalidTransition as exc:
        raise HTTPException(409, f"La tarea está en estado {exc}.") from exc
    return {"job_id": job["job_id"], "status": job["status"]}
