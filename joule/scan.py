import asyncio
import json
import logging
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace

import httpx
from fastapi import APIRouter, HTTPException, Request

from joule import ai, drafts, filters, scan_alerts, score
from joule.config import StrictModel, load_env, load_preferences, load_settings
from joule.db import connect
from joule.pipeline import evaluate
from joule.sources import (
    adzuna,
    freehire,
    getarustjob,
    golangjobs,
    hn,
    hotfix,
    jobspy,
    remoteok,
    upwork,
    weworkremotely,
    workingnomads,
)
from joule.telegram import ELIGIBLE, eligible

router = APIRouter()
logger = logging.getLogger(__name__)


async def fetch_adzuna(ctx):
    return await adzuna.search(
        ctx.client,
        ctx.preferences.roles,
        ctx.env.get("ADZUNA_APP_ID"),
        ctx.env.get("ADZUNA_APP_KEY"),
    )


async def enrich_getarustjob(ctx, candidate):
    candidate.description = await getarustjob.description(
        ctx.client, candidate.extra["slug"], candidate
    )


async def fetch_hotfix(ctx):
    return await hotfix.search(ctx.client, ctx.preferences.roles)


async def fetch_jobspy(site, ctx):
    return await jobspy.search(site, ctx.preferences, ctx.settings.results_per_search)


async def enrich_hotfix(ctx, candidate):
    candidate.description = await hotfix.description(ctx.client, candidate.source_id)


async def fetch_upwork(ctx):
    p = ctx.preferences
    floors = (p.pay.hourly_floor, p.pay.fixed_floor, p.upwork_client.payment_verified)
    return await upwork.search(ctx.auth, p.upwork_searches or p.roles, *floors)


ADAPTERS = {
    "hn": (lambda ctx: hn.search(ctx.client), None),
    "getarustjob": (lambda ctx: getarustjob.search(ctx.client), enrich_getarustjob),
    "adzuna": (fetch_adzuna, None),
    "hotfix": (fetch_hotfix, enrich_hotfix),
    "upwork": (fetch_upwork, None),
    "weworkremotely": (lambda ctx: weworkremotely.search(ctx.client), None),
    "remoteok": (lambda ctx: remoteok.search(ctx.client), None),
    **{
        site: (partial(fetch_jobspy, site), None)
        for site in ("indeed", "linkedin", "glassdoor")
    },
    "workingnomads": (
        lambda ctx: workingnomads.search(ctx.client, ctx.preferences.roles),
        None,
    ),
    "freehire": (lambda ctx: freehire.search(ctx.client, ctx.preferences.roles), None),
    "golangjobs": (lambda ctx: golangjobs.search(ctx.client), None),
}


class ScanInProgress(Exception):
    pass


class Scanner:
    def __init__(self, data_dir, client, auth, telegram=None, email=None):
        self.email = email
        self.telegram = telegram
        self.client, self.auth = client, auth
        self.data_dir = data_dir
        self.path = data_dir / "joule.db"
        self.busy = False
        self.task = None
        self.next_upwork = 0.0
        # Present only while the owner has scheduled Upwork Scans switched on.
        self.schedule_flag = data_dir / "upwork-schedule-on"

    def tick(self):
        settings = load_settings(self.data_dir)
        now = datetime.now(UTC)
        try:
            with closing(connect(self.path)) as db, db:
                evaluate(db, settings, now)
        except Exception:
            logger.exception("Pipeline evaluation failed; continuing Scan/purge tick")
        cutoff = now - timedelta(hours=settings.upwork.retention_hours)
        with closing(connect(self.path)) as db, db:
            db.execute(
                "UPDATE jobs SET description=NULL, pay_min=NULL, pay_max=NULL, "
                "pay_currency=NULL, pay_period=NULL, extra=NULL, content_purged_at=? "
                "WHERE source='upwork' AND content_purged_at IS NULL "
                "AND first_seen_at < ?",
                (now.isoformat(), cutoff.isoformat()),
            )
        minutes = settings.schedule.upwork_minutes
        if (
            minutes is not None
            and self.schedule_flag.exists()
            and "upwork" in settings.sources
            and self.auth.path.exists()
            and time.monotonic() >= self.next_upwork
        ):
            try:
                self.start(
                    ["upwork"], "scheduled", settings, load_preferences(self.data_dir)
                )
            except ScanInProgress:
                return
            self.next_upwork = time.monotonic() + minutes * 60

    async def run_schedule(self):
        while True:
            await asyncio.sleep(60)
            try:
                self.tick()
            except Exception:
                logger.exception("Scheduled Scan/purge tick failed")

    def start(self, sources, trigger, settings, preferences, *, job_ids=None):
        if self.busy:
            raise ScanInProgress
        with closing(connect(self.path)) as db, db:
            scan_id = db.execute(
                "INSERT INTO scans (sources, trigger, started_at, status, per_source) "
                "VALUES (?, ?, ?, 'running', '{}')",
                (json.dumps(sources), trigger, datetime.now(UTC).isoformat()),
            ).lastrowid
        ctx = SimpleNamespace(
            trigger=trigger,
            client=self.client,
            auth=self.auth,
            preferences=preferences,
            settings=settings,
            job_ids=job_ids,
            env=load_env(self.data_dir),
        )
        self.task = asyncio.create_task(self._run(scan_id, sources, settings, ctx))
        self.busy = True
        return scan_id

    async def _run(self, scan_id, sources, settings, ctx):
        progress, status = {}, "failed"
        try:
            with closing(connect(self.path)) as db:
                db.create_function("tidy", 1, filters.tidy)

                def save():
                    with db:
                        db.execute(
                            "UPDATE scans SET per_source=? WHERE id=?",
                            (json.dumps(progress), scan_id),
                        )

                for source in sources:
                    counts = progress[source] = dict.fromkeys(
                        ("new", "duplicate", "filtered", "scored"), 0
                    )
                    counts["errors"] = []
                    if ctx.job_ids is not None:
                        continue
                    try:
                        async with asyncio.timeout(settings.source_timeout_seconds):
                            await self._scan_source(db, source, settings, ctx, counts)
                    except Exception as error:
                        logger.exception("Scan Source %s failed", source)
                        counts["errors"].append(f"{type(error).__name__}: {error}")
                    save()
                stamp = score.fingerprint(self.data_dir, settings)
                limit = asyncio.Semaphore(3)
                graded = 0
                scoring_errors = {}
                async for source, error in score.scan_queue(
                    db, sources, settings, self.data_dir, stamp, job_ids=ctx.job_ids
                ):
                    if error is None:
                        progress[source]["scored"] += 1
                    else:
                        errors = progress[source]["errors"]
                        key = (source, error.causes)
                        index, count = scoring_errors.get(key, (len(errors), 0))
                        if not count:
                            errors.append("")
                        count += 1
                        scoring_errors[key] = (index, count)
                        noun = "Job" if count == 1 else "Jobs"
                        errors[index] = (
                            f"Scoring failed for {count} {noun}: "
                            + "; ".join(error.causes)
                        )
                    graded += 1
                    # Persist progress in batches so the dashboard sees scoring move.
                    if graded % 10 == 0:
                        save()

                if self.telegram and "upwork" in sources and ctx.job_ids is None:
                    drafted = 0

                    async def draft(job):
                        nonlocal drafted
                        id, source = job["id"], job["source"]
                        async with limit:
                            try:
                                await drafts.write(
                                    db,
                                    job,
                                    "proposal",
                                    None,
                                    settings,
                                    self.data_dir,
                                    self.auth,
                                )
                                drafted += 1
                            except ai.AIError as error:
                                progress[source]["errors"].append(
                                    f"Draft {id}: {error}"
                                )

                    # Every eligible Job still without a draft, so a failed draft
                    # is retried on the next Scan of its Source.
                    undrafted = db.execute(
                        f"SELECT * FROM jobs WHERE {ELIGIBLE} "
                        "AND NOT EXISTS (SELECT 1 FROM drafts WHERE job_id=jobs.id "
                        "AND kind='proposal')",
                        eligible(settings),
                    ).fetchall()
                    await asyncio.gather(*map(draft, undrafted))
                    if drafted:
                        try:
                            await self.telegram.alert(drafted, settings)
                        except Exception:
                            logger.exception("Telegram alert failed")
                status = "done"
        except asyncio.CancelledError:
            status = "interrupted"
            raise
        finally:
            try:
                with closing(connect(self.path)) as db, db:
                    db.execute(
                        "UPDATE scans SET status=?, finished_at=?, per_source=? WHERE id=?",
                        (
                            status,
                            datetime.now(UTC).isoformat(),
                            json.dumps(progress),
                            scan_id,
                        ),
                    )
                await scan_alerts.scheduled_upwork(
                    self.data_dir, self.telegram, ctx.trigger, status, progress
                )
            finally:
                self.busy = False
                if self.email and status != "interrupted":
                    self.email.wake.set()

    async def _scan_source(self, db, source, settings, ctx, counts):
        days = settings.source_max_age_days.get(source, settings.max_age_days)
        cutoff = datetime.now(UTC) - timedelta(days=days)
        fetch, enrich = ADAPTERS[source]
        candidates = await fetch(ctx)
        # Existing Working Nomads Jobs predate apply_url capture. Refresh only
        # destination metadata, including Jobs now older than the Scan cutoff.
        if source == "workingnomads":
            with db:
                db.executemany(
                    "UPDATE jobs SET extra=json_set(coalesce(extra, '{}'), "
                    "'$.apply_url', ?) WHERE source='workingnomads' AND source_id=?",
                    [
                        (candidate.extra["apply_url"], candidate.source_id)
                        for candidate in candidates
                        if candidate.extra.get("apply_url")
                    ],
                )
        new = [
            candidate
            for candidate in candidates
            if not (candidate.posted_at and candidate.posted_at < cutoff)
            and not db.execute(
                "SELECT 1 FROM jobs WHERE source=? AND source_id=?",
                (candidate.source, candidate.source_id),
            ).fetchone()
        ]
        limit = asyncio.Semaphore(5)

        async def add(candidate):
            if enrich:
                async with limit:
                    try:
                        await enrich(ctx, candidate)
                    except Exception as error:
                        logger.exception(
                            "Enrichment failed for %s", candidate.source_id
                        )
                        counts["errors"].append(f"{type(error).__name__}: {error}")
            self._insert(db, candidate, ctx.preferences, counts)

        await asyncio.gather(*map(add, new))
        if source == "freehire":
            links = {candidate.source_id: candidate.link for candidate in candidates}

            async def repair(slug):
                link = links.get(slug)
                if not link:
                    async with limit:
                        try:
                            link = await freehire.application_link(ctx.client, slug)
                        except httpx.HTTPError as error:
                            counts["errors"].append(f"FreeHire link for {slug}: {error}")
                            return
                if link:
                    with db:
                        db.execute(
                            "UPDATE jobs SET link=? WHERE source='freehire' "
                            "AND source_id=? AND link=''",
                            (link, slug),
                        )

            missing = db.execute(
                "SELECT source_id FROM jobs WHERE source='freehire' AND link=''"
            ).fetchall()
            await asyncio.gather(*(repair(row["source_id"]) for row in missing))

    def _insert(self, db, candidate, preferences, counts):
        primary = None
        if candidate.source != "upwork" and candidate.company:
            names = tuple(map(filters.tidy, (candidate.company, candidate.title)))
            primary = db.execute(
                "SELECT id FROM jobs WHERE primary_id IS NULL AND source != 'upwork' "
                "AND tidy(COALESCE(company, ''))=? AND tidy(title)=? "
                "AND ((remote=1 AND ?=1) OR city COLLATE NOCASE=?) ORDER BY id LIMIT 1",
                (*names, candidate.remote, candidate.city),
            ).fetchone()
        reason = None if primary else filters.filter_reason(candidate, preferences)
        values = candidate.model_dump(mode="json") | {
            "extra": json.dumps(candidate.extra),
            "first_seen_at": datetime.now(UTC).isoformat(),
            "primary_id": primary["id"] if primary else None,
            "filtered_reason": reason,
            "location_unclear": int(filters.location_unclear(candidate)),
        }
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with db:
            cursor = db.execute(
                f"INSERT OR IGNORE INTO jobs ({columns}) VALUES ({placeholders})",
                tuple(values.values()),
            )
        if cursor.rowcount:
            counts["duplicate" if primary else "filtered" if reason else "new"] += 1


class ScanRequest(StrictModel):
    sources: list[str] | None = None


@router.post("/api/scans", status_code=202)
async def start_scan(request: Request, body: ScanRequest):
    try:
        settings = load_settings(request.app.state.data_dir)
        preferences = load_preferences(request.app.state.data_dir)
    except Exception as error:
        raise HTTPException(422, str(error)) from error
    requested = body.sources
    if requested is not None and any(
        source not in settings.sources or source not in ADAPTERS for source in requested
    ):
        raise HTTPException(422, "Unknown or disabled source")
    sources = requested or [s for s in settings.sources if s in ADAPTERS]
    try:
        scanner = request.app.state.scanner
        return {"id": scanner.start(sources, "manual", settings, preferences)}
    except ScanInProgress:
        raise HTTPException(409, "Scan in progress") from None


class ScheduleRequest(StrictModel):
    upwork: bool


@router.put("/api/schedule")
async def set_schedule(request: Request, body: ScheduleRequest):
    flag = request.app.state.scanner.schedule_flag
    if body.upwork:
        flag.touch()
    else:
        flag.unlink(missing_ok=True)
    return {"upwork": body.upwork}


@router.get("/api/scans/{scan_id}")
async def get_scan(request: Request, scan_id: int):
    with closing(connect(request.app.state.data_dir / "joule.db")) as db:
        row = db.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Scan not found")
    result = dict(row)
    for key in ("sources", "per_source"):
        result[key] = json.loads(result[key] or "{}")
    return result
