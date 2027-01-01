from __future__ import annotations

import logging
import secrets
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import ARRAY, String, and_, any_, bindparam, event, exists, func, or_, select, update
from sqlalchemy.orm import ORMExecuteState, Session, aliased

from . import igdb
from .achievements import delete_item
from .models import Profile, SyncRun, utcnow
from .util import format_exception_scrubbed, scrub_secrets

logger = logging.getLogger(__name__)

TTB_BACKFILL_LIMIT = 500
PROGRESS_INTERVAL = 1.0
VERCEL_MAX_DURATION_SECONDS = 300
LEASE_SECONDS = VERCEL_MAX_DURATION_SECONDS + 30
STALE_RUN_HOURS = 24
SYNC_STEP_SECONDS = 20
MAX_ATTEMPTS = 3
GIVE_UP_MESSAGE = "Sync stopped after repeated interruptions"
UNEXPECTED_MESSAGE = "Sync failed unexpectedly; check server logs."
STALE_MESSAGE = "Sync stopped: nobody resumed it"
NO_PROGRESS = {"progress_stage": None, "progress_done": None, "progress_total": None}


class LeaseLost(BaseException): ...


HELD_RUN = "sync_run_id"


def hold_run(db: Session) -> None:
    run_id = db.info.get(HELD_RUN)
    if run_id is None:
        return
    held = select(SyncRun.id).where(SyncRun.id == run_id).with_for_update(read=True, key_share=True)
    if db.connection().execute(held).first() is None:
        raise LeaseLost


@event.listens_for(Session, "before_flush")
def _hold_run_before_flush(db: Session, *_: object) -> None:
    hold_run(db)


@event.listens_for(Session, "do_orm_execute")
def _hold_run_before_write(state: ORMExecuteState) -> None:
    locks_rows = getattr(state.statement, "_for_update_arg", None) is not None
    if state.is_insert or state.is_update or state.is_delete or locks_rows:
        hold_run(state.session)


def lease_deadline():
    return utcnow() + timedelta(seconds=LEASE_SECONDS)


class Progress:
    def __init__(
        self, db: Session, run_id: int, token: str | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.db, self.run_id, self.token, self.clock = db, run_id, token, clock
        self._last = float("-inf")

    def stage(self, label: str, total: int | None = None, done: int = 0) -> None:
        self._write(progress_stage=label, progress_done=done if total is not None else None, progress_total=total)

    def step(self, done: int) -> None:
        if self.clock() - self._last >= PROGRESS_INTERVAL:
            self._write(progress_done=done)

    def _write(self, **values: Any) -> None:
        self._last = self.clock()
        try:
            result = self.db.execute(
                update(SyncRun)
                .where(SyncRun.id == self.run_id, *([SyncRun.lease_token == self.token] if self.token else []))
                .values(lease_until=lease_deadline(), **values)
            )
            self.db.commit()
            lost = result.rowcount == 0
        except Exception:
            logger.debug("Progress write for run %s skipped", self.run_id, exc_info=True)
            self.db.rollback()
            return
        if lost:
            raise LeaseLost


_progress: ContextVar[Progress | None] = ContextVar("sync_progress", default=None)


def progress_stage(label: str, total: int | None = None, done: int = 0) -> None:
    if reporter := _progress.get():
        reporter.stage(label, total, done)


def progress_step(done: int) -> None:
    if reporter := _progress.get():
        reporter.step(done)


@dataclass
class StepContext:
    db: Session
    run: SyncRun
    profile_id: int
    counts: dict[str, Any]
    skipped: list[dict[str, str]]
    data: dict[str, Any]
    cursor: Any
    deadline: float
    clock: Callable[[], float] = time.monotonic
    out_of_time: bool = False
    done: int = 0
    total: int | None = None
    label: str = ""

    def count_items(self, total: int) -> None:
        if self.total is None:
            self.total = total
        progress_stage(self.label, self.total, self.done)

    def time_left(self) -> float:
        return self.deadline - self.clock()

    def each(self, items: Iterable[Any], key: Callable[[Any], Any]) -> Iterator[Any]:
        for item in items:
            item_key = key(item)
            if self.cursor is not None and item_key <= self.cursor:
                continue
            if self.time_left() <= 0:
                self.out_of_time = True
                return
            yield item
            self.cursor = item_key
            self.done += 1
            progress_step(self.done)


@dataclass(frozen=True)
class Phase:
    name: str
    label: str
    fn: Callable[[StepContext], bool]


@dataclass(frozen=True)
class SyncSpec:
    count_keys: tuple[str, ...]
    user_errors: tuple[type[Exception], ...]
    phases: tuple[Phase, ...]


def planned_phase(
    name: str,
    label: str,
    plan: Callable[[StepContext], list[Any]],
    work: Callable[[StepContext, Any], None],
    key: Callable[[Any], Any] = lambda item: item[0],
) -> Phase:

    def run(ctx: StepContext) -> bool:
        if "todo" not in ctx.data:
            ctx.data["todo"] = plan(ctx)
        ctx.count_items(len(ctx.data["todo"]))
        for item in ctx.each(ctx.data["todo"], key):
            work(ctx, item)
        if ctx.out_of_time:
            return False
        del ctx.data["todo"]
        return True

    return Phase(name, label, run)


def among(column: Any, values: Iterable[Any]) -> Any:
    return column == any_(bindparam("values", list(values), type_=ARRAY(column.type), unique=True))


def keyset_order(column: Any) -> Any:
    return column.collate("C") if isinstance(column.type, String) else column


KEYSET_BATCH = 50


def keyset_phase(
    name: str, label: str, model: Any, key: str, where: Callable[[StepContext], list[Any]], work: Callable
) -> Phase:

    def run(ctx: StepContext) -> bool:
        column = keyset_order(getattr(model, key))
        if ctx.total is None:
            ctx.count_items(count_rows(ctx.db, model, ctx.profile_id, *where(ctx)))
        else:
            ctx.count_items(ctx.total)
        while True:
            query = select(model).where(model.profile_id == ctx.profile_id, *where(ctx))
            if ctx.cursor is not None:
                query = query.where(column > ctx.cursor)
            rows = ctx.db.scalars(query.order_by(column).limit(KEYSET_BATCH)).all()
            if not rows:
                return True
            for row in ctx.each(rows, lambda row: getattr(row, key)):
                if work(ctx, row):
                    return True
            if ctx.out_of_time:
                return False

    return Phase(name, label, run)


def remove_absent_phase(model: Any, key: str, store: str, kept: Callable[[Any, set[str]], bool] | None = None) -> Phase:
    def work(ctx: StepContext, row: Any) -> None:
        if kept and kept(row, set(ctx.data.get("failed_sources", []))):
            return
        delete_item(ctx.db, ctx.profile_id, store, getattr(row, key))
        ctx.db.delete(row)
        ctx.db.commit()
        ctx.counts["removed"] += 1

    return keyset_phase(
        "remove_absent",
        "Removing games you no longer have",
        model,
        key,
        lambda ctx: [~among(getattr(model, key), ctx.data["present"])],
        work,
    )


def count_rows_phase(model: Any, filters: dict[str, Any]) -> Phase:
    def run(ctx: StepContext) -> bool:
        for count_key, where in filters.items():
            ctx.counts[count_key] = count_rows(ctx.db, model, ctx.profile_id, where)
        return True

    return Phase("counts", "Counting", run)


def _backfill_time_to_beat(ctx: StepContext) -> bool:
    try:
        igdb.backfill_time_to_beat(ctx.db, TTB_BACKFILL_LIMIT)
    except Exception as exc:
        ctx.db.rollback()
        ctx.counts["time_to_beat_errors"] = ctx.counts.get("time_to_beat_errors", 0) + 1
        logger.warning("Time-to-beat backfill after a sync skipped: %s", exc)
    return True


TIME_TO_BEAT_PHASE = Phase("time_to_beat", "Looking up time to beat", _backfill_time_to_beat)


@dataclass(frozen=True)
class Claim:
    run_id: int
    token: str


def claim(db: Session, profile_id: int | None = None, run_id: int | None = None) -> Claim | None:
    if profile_id is None and run_id is not None:
        profile_id = db.scalar(select(SyncRun.profile_id).where(SyncRun.id == run_id))
    if profile_id is not None:
        db.execute(select(Profile.id).where(Profile.id == profile_id).with_for_update())
    now = utcnow()
    other = aliased(SyncRun)
    busy = exists().where(
        other.profile_id == SyncRun.profile_id,
        other.status == "running",
        other.lease_until > now,
        other.id != SyncRun.id,
    )
    free = or_(
        SyncRun.status == "queued",
        and_(SyncRun.status == "running", _lease_ended(now)),
    )
    candidate = select(SyncRun.id).where(free, ~busy)
    if profile_id is not None:
        candidate = candidate.where(SyncRun.profile_id == profile_id)
    if run_id is not None:
        candidate = candidate.where(SyncRun.id == run_id)
    candidate = candidate.order_by(SyncRun.id).limit(1).with_for_update(skip_locked=True)
    token = secrets.token_hex(16)
    row = db.execute(
        update(SyncRun)
        .where(SyncRun.id == candidate.scalar_subquery())
        .values(status="running", lease_token=token, lease_until=lease_deadline(), attempts=SyncRun.attempts + 1)
        .returning(SyncRun.id)
        .execution_options(synchronize_session=False)
    ).first()
    db.commit()
    return Claim(row[0], token) if row else None


def fail_stale_runs(db: Session, profile_id: int | None = None) -> None:
    now = utcnow()
    db.execute(
        update(SyncRun)
        .where(
            SyncRun.started_at < now - timedelta(hours=STALE_RUN_HOURS),
            or_(SyncRun.status == "queued", and_(SyncRun.status == "running", _lease_ended(now))),
            *([SyncRun.profile_id == profile_id] if profile_id is not None else []),
        )
        .values(status="failed", error_message=STALE_MESSAGE, finished_at=now, lease_until=None, **NO_PROGRESS)
        .execution_options(synchronize_session=False)
    )
    db.commit()


def _lease_ended(now):
    return or_(SyncRun.lease_until.is_(None), SyncRun.lease_until < now)


def _guarded_update(db: Session, run_id: int, token: str, **values: Any) -> bool:
    result = db.execute(
        update(SyncRun)
        .where(SyncRun.id == run_id, SyncRun.lease_token == token, SyncRun.status == "running")
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    db.commit()
    db.expire_all()
    return result.rowcount == 1


def _summary(counts: dict[str, Any], skipped: list[dict[str, str]]) -> dict[str, Any]:
    return {**counts, "skipped_sources": skipped}


def _fail(db: Session, run_id: int, token: str, message: str, summary: dict[str, Any]) -> None:
    _guarded_update(
        db,
        run_id,
        token,
        status="failed",
        error_message=message,
        summary=summary,
        finished_at=utcnow(),
        lease_until=None,
        **NO_PROGRESS,
    )


def advance(
    db: Session,
    run_id: int,
    token: str,
    budget_seconds: float | None,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    run = db.get(SyncRun, run_id, populate_existing=True)
    if run is None or run.lease_token != token:
        return
    from .stores import STORES_BY_NAME

    platform = run.platform
    spec: SyncSpec | None = None
    counts: dict[str, Any] = {}
    skipped: list[dict[str, str]] = []
    reset = None
    try:
        spec = STORES_BY_NAME[platform].sync
        phases = [*spec.phases, TIME_TO_BEAT_PHASE]
        saved = run.state or {}
        counts.update({**dict.fromkeys(spec.count_keys, 0), **saved.get("counts", {})})
        skipped.extend(saved.get("skipped", []))
        if run.attempts > MAX_ATTEMPTS:
            _fail(db, run_id, token, GIVE_UP_MESSAGE, _summary(counts, skipped))
            return
        deadline = float("inf") if budget_seconds is None else clock() + budget_seconds
        ctx = StepContext(
            db,
            run,
            run.profile_id,
            counts,
            skipped,
            saved.get("data", {}),
            saved.get("cursor"),
            deadline,
            clock,
            done=saved.get("done", 0),
            total=saved.get("total"),
        )
        index = saved.get("phase", 0)
        reporter = Progress(db, run_id, token)
        reset = _progress.set(reporter)
        db.info[HELD_RUN] = run_id
        while index < len(phases):
            phase = phases[index]
            ctx.label = phase.label
            if ctx.cursor is None:
                reporter.stage(phase.label)
            started = time.monotonic()
            finished = phase.fn(ctx)
            logger.info(
                "%s sync phase %s %s after %.1fs, %d items done",
                platform,
                phase.name,
                "finished" if finished else "paused",
                time.monotonic() - started,
                ctx.done,
            )
            if finished:
                index, ctx.cursor, ctx.done, ctx.total, ctx.out_of_time = index + 1, None, 0, None, False
            state = {
                "phase": index,
                "cursor": ctx.cursor,
                "data": ctx.data,
                "counts": counts,
                "skipped": skipped,
                "done": ctx.done,
                "total": ctx.total,
            }
            last = index >= len(phases)
            out_of_budget = ctx.time_left() <= 0
            values: dict[str, Any] = {"state": state, "summary": _summary(counts, skipped)}
            if last:
                values.update(status="completed", finished_at=utcnow(), lease_until=None, **NO_PROGRESS)
            elif out_of_budget:
                values.update(lease_until=None, attempts=0)
            else:
                values.update(lease_until=lease_deadline())
            if not _guarded_update(db, run_id, token, **values):
                return
            if last or out_of_budget:
                return
    except LeaseLost:
        db.rollback()
    except Exception as exc:
        trace = format_exception_scrubbed()
        db.rollback()
        if db.scalar(select(SyncRun.id).where(SyncRun.id == run_id)) is None:
            return
        logger.error("%s sync run %s failed\n%s", platform, run_id, trace)
        message = (
            scrub_secrets(str(exc)) if spec is not None and isinstance(exc, spec.user_errors) else UNEXPECTED_MESSAGE
        )
        with suppress(LeaseLost):
            _fail(db, run_id, token, message, _summary(counts, skipped))
    finally:
        db.info.pop(HELD_RUN, None)
        if reset is not None:
            _progress.reset(reset)


def run_sync(db: Session, run_id: int) -> None:
    if claimed := claim(db, run_id=run_id):
        advance(db, claimed.run_id, claimed.token, None)


def unmatched_games(model: Any) -> Any:
    return and_(model.igdb_id.is_(None), model.app_type.in_(["game", "dlc"]))


def count_rows(db: Session, model: Any, profile_id: int, *where: Any) -> int:
    return db.scalar(select(func.count()).select_from(model).where(model.profile_id == profile_id, *where)) or 0
