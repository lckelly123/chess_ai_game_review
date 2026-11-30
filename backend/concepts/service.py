"""A serialized backfill that yields to the existing engine/coach queue."""

import asyncio
from contextlib import asynccontextmanager
import logging

from starlette.concurrency import run_in_threadpool

from . import classification_enabled
from .classifier import CONCEPT_VERSION, open_classifier

logger = logging.getLogger(__name__)


async def database_call(function, *args):
    # Cancelling an asyncio task cannot stop a database call already executing
    # in a thread. Let its transaction close before lifespan teardown returns.
    task = asyncio.create_task(run_in_threadpool(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class ConceptClassificationService:
    def __init__(self, database, tasks, reviews, *, classifier_factory=None):
        self.db = database
        self.tasks = tasks
        self.reviews = reviews
        self.classifier_factory = classifier_factory or open_classifier
        self.enabled = classification_enabled()
        self.wake = asyncio.Event()
        self.worker = None

    def start(self):
        if not self.enabled:
            return
        self.worker = asyncio.create_task(self._run())
        self.tasks.add(self.worker)
        self.worker.add_done_callback(self.tasks.discard)
        self.notify()

    def notify(self):
        if self.enabled:
            self.wake.set()

    async def retry(self, game_id):
        if not self.enabled:
            return
        await database_call(self.db.retry_concept_classification, game_id)
        self.notify()

    async def _run(self):
        while True:
            await self.wake.wait()
            self.wake.clear()
            try:
                await self._drain()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Concept classification queue stopped (%s).", type(exc).__name__)

    @asynccontextmanager
    async def _claim_when_idle(self):
        locked = False
        try:
            # Match the reset path's lock order. Release the start lock before
            # the model call so new reviews can queue and take priority next.
            async with self.reviews.start_lock:
                if any(not task.done() for task in self.reviews.active.values()):
                    move = None
                else:
                    await self.reviews.coach_lock.acquire()
                    locked = True
                    move = await database_call(self.db.claim_concept_position)
            yield move
        finally:
            if locked:
                self.reviews.coach_lock.release()

    async def _drain(self):
        while self.enabled:
            # Await the whole review queue, not just the game being classified.
            # Shielding keeps a classifier shutdown from cancelling review jobs.
            reviews = [task for task in self.reviews.active.values() if not task.done()]
            if reviews:
                await asyncio.shield(asyncio.gather(*reviews, return_exceptions=True))
                continue
            # An idle backfill must not briefly lock out direct coach requests
            # just to discover that there is no eligible work.
            if not await database_call(self.db.has_pending_concepts):
                return
            async with self._claim_when_idle() as move:
                if move is None:
                    # A queued review will notify us when it finishes.
                    return
                try:
                    async with self.classifier_factory() as classifier:
                        result = await classifier.classify(
                            move["fen_before"], move["position_evidence"], game_id=move["game_id"],
                            move_id=move["move_id"], decision_ply=move["decision_ply"],
                            langsmith_extra={"metadata": {
                                "game_id": move["game_id"], "move_id": move["move_id"],
                                "decision_ply": move["decision_ply"], "classifier_version": CONCEPT_VERSION,
                            }},
                        )
                    await database_call(self.db.save_concept_classification, move, result)
                except asyncio.CancelledError:
                    await database_call(self.db.release_concept_position, move)
                    raise
                except Exception as exc:
                    logger.warning("Position concept classification failed (%s).", type(exc).__name__)
                    await database_call(self.db.fail_concept_classification, move,
                        "Position classification could not finish. Saved reviews are kept; resume to try again.")
                    # The database pauses this game's remaining positions on a
                    # failure; other games can still finish without retry loops.
