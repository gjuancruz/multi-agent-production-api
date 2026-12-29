import asyncio
import logging

from langchain_core.messages import HumanMessage
from langgraph.types import Command
from openinference.instrumentation import using_attributes
from opentelemetry.trace import Status, StatusCode
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from app.jobs import Jobs
from app.requests import build_request, parse_request

logger = logging.getLogger(__name__)


def initial_state(payload: dict) -> dict:
    if payload["query"] is not None:
        query = payload["query"]
        request = parse_request(query, payload["offline"])
    else:
        request = build_request(payload["country"], payload["years"], payload["offline"])
        start, end = request["years"]
        query = f"Población de {request['country_name']} entre {start} y {end}."
    return {
        "messages": [HumanMessage(content=query)],
        "request": request,
        "task_completed": False,
        "contributions": [],
        "commentary_requested": payload["commentary"],
    }


async def execute(job_id: str, jobs: Jobs, graph, tracer) -> None:
    job = await jobs.change(job_id, "PENDING", "RUNNING")
    payload = job["request"]
    resume = "decision" in job
    name = "Reanudar tarea" if resume else "Ejecutar tarea"
    with using_attributes(session_id=job_id, metadata={"load_run": payload["load_run"]}):
        with tracer.start_as_current_span(name, attributes={
            "openinference.span.kind": "CHAIN",
            "job.id": job_id,
        }) as span:
            try:
                config = {"configurable": {"thread_id": job_id}, "recursion_limit": 16}
                if resume:
                    inputs = Command(resume={job["approval_id"]: job["decision"]})
                else:
                    inputs = await run_in_threadpool(initial_state, payload)
                result = await graph.ainvoke(inputs, config, durability="sync")
                interrupts = result.get("__interrupt__", ())
                if interrupts:
                    approval = interrupts[0]
                    await jobs.change(
                        job_id, "RUNNING", "AWAITING_APPROVAL", acknowledge=True,
                        approval=approval.value, approval_id=approval.id,
                    )
                else:
                    status = "REJECTED" if result.get("approved") is False else "DONE"
                    await jobs.change(
                        job_id, "RUNNING", status, acknowledge=True, approval=None,
                        result={
                            "answer": result["answer"],
                            "task_completed": result["task_completed"],
                            "commentary": result.get("commentary"),
                            "contributions": result["contributions"],
                        },
                    )
            except RedisError:
                span.set_status(Status(StatusCode.ERROR, "Error de Redis"))
                raise
            except Exception as exc:
                logger.exception("Falló la tarea %s", job_id)
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                message = str(exc) if isinstance(exc, ValueError) else "Falló la ejecución del agente."
                await jobs.change(
                    job_id, "RUNNING", "FAILED", acknowledge=True,
                    error=message, approval=None,
                )


async def work(jobs: Jobs, graph, tracer, stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        try:
            job_id = await jobs.take()
        except RedisError:
            await asyncio.sleep(1)
            continue
        if job_id is None:
            continue
        try:
            await execute(job_id, jobs, graph, tracer)
        except RedisError:
            logger.exception("Redis no disponible durante el procesamiento.")
            while not stopping.is_set():
                try:
                    job = await jobs.get(job_id)
                    if job and job["status"] == "RUNNING":
                        await jobs.change(
                            job_id, "RUNNING", "FAILED", acknowledge=True,
                            error="Se perdió la conexión con Redis durante la ejecución.",
                        )
                    elif job and job["status"] == "PENDING":
                        await jobs.change(
                            job_id, "PENDING", "PENDING", requeue=True, acknowledge=True,
                        )
                    break
                except RedisError:
                    await asyncio.sleep(1)
