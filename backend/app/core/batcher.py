"""Generic AsyncDynamicBatcher coalescing concurrent ONNX inference requests."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Callable, Generic, TypeVar

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")


@dataclass(slots=True)
class BatchOutcome(Generic[TOut]):
    """Single item result along with micro-batch telemetry."""

    value: TOut
    batch_size: int
    queue_wait_ms: float


@dataclass(slots=True)
class _QueuedItem(Generic[TIn, TOut]):
    payload: TIn
    future: asyncio.Future[BatchOutcome[TOut]]
    enqueued_at: float
    group_id: int = 0
    group_size: int = 1


class AsyncDynamicBatcher(Generic[TIn, TOut]):
    """Micro-batcher using asyncio.Queue + asyncio.Future within a bounded wait window."""

    def __init__(
        self,
        process_fn: Callable[[list[TIn]], list[TOut]],
        max_batch_size: int = 16,
        max_wait_ms: int = 15,
        max_concurrent_batches: int = 4,
        name: str = "batcher",
    ) -> None:
        if max_batch_size < 1:
            raise ValueError("max_batch_size must be >= 1")
        if max_wait_ms < 0:
            raise ValueError("max_wait_ms must be >= 0")

        self._process_fn = process_fn
        self.max_batch_size = max_batch_size
        self.max_wait_ms = max_wait_ms
        self.max_concurrent_batches = max(1, max_concurrent_batches)
        self.name = name

        self._queue: asyncio.Queue[_QueuedItem[TIn, TOut]] | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._inflight: set[asyncio.Task[None]] = set()
        self._bound_loop: asyncio.AbstractEventLoop | None = None
        self._group_seq = 0
        self._overflow: _QueuedItem[TIn, TOut] | None = None

    def _ensure_started(self) -> asyncio.Queue[_QueuedItem[TIn, TOut]]:
        loop = asyncio.get_running_loop()
        if (
            self._queue is None
            or self._bound_loop is not loop
            or self._worker_task is None
            or self._worker_task.done()
        ):
            self._bound_loop = loop
            self._queue = asyncio.Queue()
            self._semaphore = asyncio.Semaphore(self.max_concurrent_batches)
            self._inflight = set()
            self._worker_task = loop.create_task(
                self._worker_loop(), name=f"pramana-{self.name}"
            )
        return self._queue

    async def _execute_batch(
        self,
        queue: asyncio.Queue[_QueuedItem[TIn, TOut]],
        batch: list[_QueuedItem[TIn, TOut]],
        sem: asyncio.Semaphore,
    ) -> None:
        dispatch_ts = time.perf_counter()
        payloads = [item.payload for item in batch]

        try:
            results = await asyncio.to_thread(self._process_fn, payloads)
            if len(results) != len(batch):
                raise RuntimeError(
                    f"Batch processor '{self.name}' returned {len(results)} items for {len(batch)} inputs"
                )
        except Exception as exc:
            for item in batch:
                if not item.future.done():
                    item.future.set_exception(exc)
        else:
            batch_size = len(batch)
            for item, result in zip(batch, results, strict=True):
                if not item.future.done():
                    wait_ms = max(0.0, (dispatch_ts - item.enqueued_at) * 1000.0)
                    item.future.set_result(
                        BatchOutcome(
                            value=result,
                            batch_size=batch_size,
                            queue_wait_ms=wait_ms,
                        )
                    )
        finally:
            for _ in batch:
                queue.task_done()
            sem.release()

    async def _worker_loop(self) -> None:
        assert self._queue is not None
        assert self._semaphore is not None
        queue = self._queue
        sem = self._semaphore
        loop = asyncio.get_running_loop()
        wait_seconds = self.max_wait_ms / 1000.0

        while True:
            try:
                if self._overflow is not None:
                    first = self._overflow
                    self._overflow = None
                else:
                    first = await queue.get()
            except asyncio.CancelledError:
                break

            batch: list[_QueuedItem[TIn, TOut]] = [first]
            deadline = time.perf_counter() + wait_seconds

            while len(batch) < self.max_batch_size:
                while len(batch) < self.max_batch_size:
                    try:
                        nxt = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                    # Keep multi-item request groups atomic so one caller never spans two batches
                    if (
                        nxt.group_id != 0
                        and nxt.group_id != batch[-1].group_id
                        and len(batch) + nxt.group_size > self.max_batch_size
                    ):
                        self._overflow = nxt
                        break
                    batch.append(nxt)

                if self._overflow is not None or len(batch) >= self.max_batch_size:
                    break

                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    break

                try:
                    nxt = await asyncio.wait_for(queue.get(), timeout=remaining)
                    if (
                        nxt.group_id != 0
                        and nxt.group_id != batch[-1].group_id
                        and len(batch) + nxt.group_size > self.max_batch_size
                    ):
                        self._overflow = nxt
                        break
                    batch.append(nxt)
                except asyncio.TimeoutError:
                    break
                except asyncio.CancelledError:
                    for item in batch:
                        if not item.future.done():
                            item.future.cancel()
                    return

            await sem.acquire()
            task = loop.create_task(self._execute_batch(queue, batch, sem))
            self._inflight.add(task)
            task.add_done_callback(self._inflight.discard)

    async def submit(self, item: TIn) -> BatchOutcome[TOut]:
        """Submit a single item and await its batched result."""
        queue = self._ensure_started()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[BatchOutcome[TOut]] = loop.create_future()
        queue.put_nowait(
            _QueuedItem(payload=item, future=fut, enqueued_at=time.perf_counter())
        )
        return await fut

    async def submit_many(self, items: list[TIn]) -> list[BatchOutcome[TOut]]:
        """Enqueue a slice of items atomically before yielding so they coalesce cleanly."""
        if not items:
            return []
        queue = self._ensure_started()
        loop = asyncio.get_running_loop()
        now = time.perf_counter()
        self._group_seq += 1
        gid = self._group_seq
        gsize = len(items)
        futures: list[asyncio.Future[BatchOutcome[TOut]]] = []
        for item in items:
            fut: asyncio.Future[BatchOutcome[TOut]] = loop.create_future()
            queue.put_nowait(
                _QueuedItem(
                    payload=item,
                    future=fut,
                    enqueued_at=now,
                    group_id=gid,
                    group_size=gsize,
                )
            )
            futures.append(fut)
        return list(await asyncio.gather(*futures))

    async def run_unbatched(self, items: list[TIn]) -> list[BatchOutcome[TOut]]:
        """Baseline bypass executing true batch_size=1 unbatched inference per item."""
        if not items:
            return []

        def _run_one_by_one(seq: list[TIn]) -> list[TOut]:
            out: list[TOut] = []
            for item in seq:
                out.append(self._process_fn([item])[0])
            return out

        results = await asyncio.to_thread(_run_one_by_one, items)
        return [
            BatchOutcome(value=res, batch_size=1, queue_wait_ms=0.0)
            for res in results
        ]

    async def close(self) -> None:
        """Stop the background worker task and any in-flight batches gracefully."""
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        if self._inflight:
            for t in list(self._inflight):
                t.cancel()
            await asyncio.gather(*self._inflight, return_exceptions=True)
            self._inflight.clear()
        self._worker_task = None
        self._queue = None
        self._semaphore = None
        self._overflow = None
