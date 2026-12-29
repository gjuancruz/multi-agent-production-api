import json
from datetime import UTC, datetime
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import WatchError

READY = "population:ready"
ACTIVE = "population:active"


def now() -> str:
    return datetime.now(UTC).isoformat()


class InvalidTransition(Exception):
    pass


class Jobs:
    def __init__(self, redis: Redis):
        self.redis = redis

    @staticmethod
    def key(job_id: str) -> str:
        return f"population:job:{job_id}"

    async def get(self, job_id: str) -> dict | None:
        raw = await self.redis.get(self.key(job_id))
        return json.loads(raw) if raw else None

    async def enqueue(self, request: dict) -> dict:
        job_id = str(uuid4())
        timestamp = now()
        job = {
            "job_id": job_id,
            "status": "PENDING",
            "created_at": timestamp,
            "updated_at": timestamp,
            "request": request,
        }
        async with self.redis.pipeline() as transaction:
            transaction.set(self.key(job_id), json.dumps(job))
            transaction.lpush(READY, job_id)
            await transaction.execute()
        return job

    async def change(
        self, job_id: str, expected: str, status: str, *,
        requeue: bool = False, acknowledge: bool = False, **updates,
    ) -> dict:
        key = self.key(job_id)
        async with self.redis.pipeline() as transaction:
            while True:
                try:
                    await transaction.watch(key)
                    raw = await transaction.get(key)
                    if raw is None:
                        raise KeyError(job_id)
                    job = json.loads(raw)
                    if job["status"] != expected:
                        raise InvalidTransition(job["status"])
                    job.update(updates, status=status, updated_at=now())
                    transaction.multi()
                    transaction.set(key, json.dumps(job))
                    if requeue:
                        transaction.lpush(READY, job_id)
                    if acknowledge:
                        transaction.lrem(ACTIVE, 1, job_id)
                    await transaction.execute()
                    return job
                except WatchError:
                    continue

    async def recover(self) -> None:
        # Only the single worker process calls this on startup.
        for job_id in await self.redis.lrange(ACTIVE, 0, -1):
            job = await self.get(job_id)
            if job and job["status"] == "RUNNING":
                await self.change(
                    job_id, "RUNNING", "FAILED", acknowledge=True,
                    error="El proceso se interrumpió durante la ejecución.",
                )
            elif job and job["status"] == "PENDING":
                await self.change(job_id, "PENDING", "PENDING", requeue=True, acknowledge=True)
            else:
                await self.redis.lrem(ACTIVE, 1, job_id)

    async def take(self) -> str | None:
        return await self.redis.blmove(READY, ACTIVE, 1, src="RIGHT", dest="LEFT")
