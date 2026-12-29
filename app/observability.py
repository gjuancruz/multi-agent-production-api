import os
from contextlib import asynccontextmanager
from phoenix.otel import register
from openinference.instrumentation.langchain import LangChainInstrumentor
from openinference.instrumentation.openai import OpenAIInstrumentor
from starlette.concurrency import run_in_threadpool


@asynccontextmanager
async def tracing():
    project = os.getenv("PHOENIX_PROJECT_NAME", "preentrega-7")
    endpoint = os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "http://127.0.0.1:6006/v1/traces")
    provider = register(
        project_name=project,
        endpoint=endpoint,
        protocol="http/protobuf",
        batch=True,
        set_global_tracer_provider=False,
    )
    langchain = LangChainInstrumentor()
    openai = OpenAIInstrumentor()
    langchain.instrument(tracer_provider=provider)
    openai.instrument(tracer_provider=provider)
    try:
        yield provider.get_tracer(__name__)
    finally:
        openai.uninstrument()
        langchain.uninstrument()
        await run_in_threadpool(provider.shutdown)
