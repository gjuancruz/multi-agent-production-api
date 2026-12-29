import argparse
import asyncio
import os
from datetime import UTC, datetime
from time import perf_counter

import httpx
from dotenv import load_dotenv

CASES = [
    ("ARG", [2010, 2020]),
    ("CHL", [2010, 2020]),
    ("URY", [2010, 2020]),
    ("ARG", [2020, 2022]),
    ("CHL", [2020, 2022]),
]


async def poll(client, job_id, expected):
    async with asyncio.timeout(120):
        while True:
            response = await client.get(f"/tasks/{job_id}")
            response.raise_for_status()
            job = response.json()
            if job["status"] == expected:
                return job
            if job["status"] in {"DONE", "FAILED", "REJECTED", "AWAITING_APPROVAL"}:
                raise RuntimeError(f"{job_id}: {job['status']} ({job.get('error')})")
            await asyncio.sleep(0.2)


async def load(args):
    token = os.getenv("APPROVAL_TOKEN")
    if args.commentary and not token:
        raise SystemExit("Configurá APPROVAL_TOKEN para la prueba con el modelo.")
    run_id = datetime.now(UTC).strftime("carga-%Y%m%dT%H%M%S%fZ")
    print(f"Corrida {run_id}", flush=True)

    async with httpx.AsyncClient(base_url=args.url, timeout=10) as client:
        async def submit(country, years):
            started = perf_counter()
            response = await client.post("/tasks", json={
                "country": country, "years": years, "offline": True,
                "commentary": args.commentary, "load_run": run_id,
            })
            response.raise_for_status()
            return response.json()["job_id"], (perf_counter() - started) * 1000

        submitted = await asyncio.gather(*(submit(country, years) for country, years in CASES))
        job_ids = [job_id for job_id, _ in submitted]
        for job_id, milliseconds in submitted:
            print(f"202 {job_id} {milliseconds:.1f} ms", flush=True)

        if args.commentary:
            await asyncio.gather(*(poll(client, job_id, "AWAITING_APPROVAL") for job_id in job_ids))
            if not args.approve:
                answer = await asyncio.to_thread(input, "Autorizar cinco llamadas facturables a OpenAI [s/N] ")
                if answer.strip().lower() != "s":
                    raise SystemExit("Las cinco tareas quedaron en espera de aprobación.")
            decisions = await asyncio.gather(*(
                client.post(
                    f"/tasks/{job_id}/approve",
                    json={"approved": True},
                    headers={"Authorization": f"Bearer {token}"},
                )
                for job_id in job_ids
            ))
            for decision in decisions:
                decision.raise_for_status()

        results = await asyncio.gather(*(poll(client, job_id, "DONE") for job_id in job_ids))
        if any(not result["result"]["task_completed"] for result in results):
            raise RuntimeError("Al menos una comparación no pudo validarse.")
        if args.commentary and any(not result["result"]["commentary"] for result in results):
            raise RuntimeError("Falta una explicación del modelo.")
        print(f"{len(results)} de {len(CASES)} tareas completadas", flush=True)


if __name__ == "__main__":
    load_dotenv()
    parser = argparse.ArgumentParser(description="Envía cinco tareas concurrentes a FastAPI.")
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--commentary", action="store_true", help="Incluye llamadas facturables.")
    parser.add_argument("--approve", action="store_true", help="Autoriza de forma explícita las cinco llamadas.")
    asyncio.run(load(parser.parse_args()))
