"""Entry point for the LinkedIn jobs nightly Telegram digest.

Run from ``linkedin_jobs_notification/`` (usually via the repo's ``run.sh``)::

    uv run python main.py                # scrape, send one digest, mark seen
    uv run python main.py --dry-run      # scrape + print preview, no Telegram
    uv run python main.py --profile voip --limit 3 --dry-run

Behaviour:
  * loads the saved LinkedIn browser session (cookies, no password)
  * searches each configured profile sequentially
  * scrapes details only for job IDs not seen before
  * drops titles that don't match the configured title filters
  * sends ONE Telegram digest for the whole run (chunked at 4096 chars)
  * marks jobs as seen only after Telegram accepted the digest
  * alerts on Telegram when the LinkedIn session has expired
"""
import argparse
import asyncio
import fcntl
import logging
import random
import sys
import unicodedata
from pathlib import Path
from typing import Optional, Sequence, Set, Tuple

from linkedin_scraper import BrowserManager
from linkedin_scraper.core import is_logged_in
from linkedin_scraper.models.job import Job
from linkedin_scraper.scrapers.job import JobScraper
from linkedin_scraper.scrapers.job_search import JobSearchScraper

from config import AppConfig, FilterConfig, SearchProfile, load_config
from notifier import (
    _format_digest_entries,
    send_jobs_digest,
    send_text,
)
from store import SeenJobsStore

logger = logging.getLogger(__name__)

SESSION_EXPIRED_MESSAGE = (
    "Jobwatch: LinkedIn session expired. Run create_session.py on a computer "
    "with a visible browser, then copy linkedin_session.json here."
)
SESSION_MISSING_MESSAGE = (
    "Jobwatch: linkedin_session.json not found. Run create_session.py on a "
    "computer with a visible browser, then copy linkedin_session.json here."
)

AUTH_URL_BLOCKERS = (
    "/login",
    "/authwall",
    "/checkpoint",
    "/challenge",
    "/uas/login",
    "/uas/consumer-email-challenge",
    "/signup",
)


class SessionExpiredError(Exception):
    """Raised when LinkedIn asks us to log in again."""


def setup_logging() -> None:
    logs_dir = Path("logs")
    logs_dir.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(logs_dir / "run.log", encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def _norm(text: str) -> str:
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = value.encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(value.replace("/", " ").replace("-", " ").split())


def _title_allowed(title: str, filters: FilterConfig) -> bool:
    """Return True when the scraped title passes include/exclude rules."""
    t = _norm(title)
    if not t:
        return False

    for phrase in filters.exclude_titles:
        p = _norm(phrase)
        if p and p in t:
            logger.debug("Title %r excluded by %r", title, phrase)
            return False

    if filters.include_titles:
        if not any(_norm(phrase) and _norm(phrase) in t for phrase in filters.include_titles):
            logger.debug("Title %r did not match any include_titles", title)
            return False

    return True


async def _has_auth_cookie(page) -> bool:
    try:
        cookies = await page.context.cookies(["https://www.linkedin.com"])
    except Exception:
        return False
    return any(c.get("name") == "li_at" and c.get("value") for c in cookies)


async def _ensure_session(page) -> None:
    """Raise SessionExpiredError if the loaded session is not authenticated."""
    if not await _has_auth_cookie(page):
        raise SessionExpiredError("li_at cookie missing from saved session")
    url = (page.url or "").lower()
    if any(blocker in url for blocker in AUTH_URL_BLOCKERS):
        raise SessionExpiredError(f"redirected to {page.url}")
    # Only meaningful once a LinkedIn page (not about:blank) is loaded.
    if "linkedin.com" in url:
        try:
            logged_in = await is_logged_in(page)
        except Exception:
            logged_in = True
        if not logged_in:
            raise SessionExpiredError("LinkedIn page shows the logged-out view")


async def _send_alert(config: AppConfig, text: str) -> None:
    try:
        await send_text(config.telegram, text)
    except Exception:  # noqa: BLE001 - alerting must never mask the real error
        logger.exception("Could not send Telegram alert")


async def _run_profile(
    profile: SearchProfile,
    browser: BrowserManager,
    store: SeenJobsStore,
    config: AppConfig,
    seen_in_run: Set[str],
    limit_override: Optional[int] = None,
    dry_run: bool = False,
) -> list[Tuple[str, Job, str]]:
    """Run one search profile, returning pending (profile, job, job_id) entries."""
    limit = profile.limit if limit_override is None else min(profile.limit, limit_override)
    logger.info(
        "Profile '%s': keywords=%r location=%r remote=%s limit=%d",
        profile.name, profile.keywords, profile.location, profile.remote, limit,
    )

    search_scraper = JobSearchScraper(browser.page)
    job_urls = await search_scraper.search(
        keywords=profile.keywords,
        location=profile.location,
        limit=limit,
        remote=profile.remote,
        posted_within_hours=profile.posted_within_hours,
    )
    logger.info("Profile '%s': %d job URL(s) returned.", profile.name, len(job_urls))

    await _ensure_session(browser.page)

    entries: list[Tuple[str, Job, str]] = []
    for index, url in enumerate(job_urls):
        job_id = url.split("?")[0].rstrip("/")
        if job_id in seen_in_run:
            logger.debug("Already handled in this run: %s", job_id)
            continue
        if not await store.is_new(job_id):
            logger.debug("Already seen in an earlier run: %s", job_id)
            continue
        seen_in_run.add(job_id)

        try:
            job = await JobScraper(browser.page).scrape(url)
        except Exception:  # noqa: BLE001 - one bad job must not stop the profile
            logger.exception("Failed to scrape job details for %s — skipping.", url)
            continue

        await _ensure_session(browser.page)

        if not _title_allowed(job.job_title or "", config.filters):
            logger.info("Filtered out by title rules: %r (%s)", job.job_title, job.company)
            if not dry_run:
                await store.mark_seen(job_id, profile.name)
            continue

        entries.append((profile.name, job, job_id))

        # Politeness: don't hammer LinkedIn with back-to-back page loads.
        if index < len(job_urls) - 1 and not dry_run:
            await asyncio.sleep(random.uniform(2.0, 4.5))

    return entries


def _acquire_lock():
    """Return an open lock file handle, or None if another run is active."""
    lock_path = Path("run.lock")
    handle = lock_path.open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


async def run(
    config_path: str | Path = "config.yaml",
    *,
    dry_run: bool = False,
    limit: Optional[int] = None,
    profile_filter: Optional[str] = None,
) -> int:
    """Main async entry point. Returns a process exit code."""
    config = load_config(config_path)

    session_path = Path(config.linkedin.session_file)
    if not session_path.exists():
        logger.error("%s (looked for %s)", SESSION_MISSING_MESSAGE, session_path.resolve())
        if not dry_run:
            await _send_alert(config, SESSION_MISSING_MESSAGE)
        return 2

    # It holds auth cookies: make sure it is not group/world readable.
    try:
        session_path.chmod(0o600)
    except OSError:
        logger.warning("Could not tighten permissions on %s", session_path)

    profiles = list(config.searches)
    if profile_filter:
        needle = profile_filter.strip().lower()
        profiles = [p for p in profiles if needle in p.name.lower()]
    if not profiles:
        logger.error("No search profiles matched %r", profile_filter)
        return 2

    lock = _acquire_lock()
    if lock is None:
        logger.warning("Another jobwatch run is still in progress; exiting.")
        return 0

    try:
        async with SeenJobsStore(session_path.with_suffix("").as_posix() + "_seen.db") as store:
            async with BrowserManager() as browser:
                await browser.load_session(str(session_path))

                if not await _has_auth_cookie(browser.page):
                    raise SessionExpiredError("li_at cookie missing from saved session")

                seen_in_run: Set[str] = set()
                entries: list[Tuple[str, Job, str]] = []

                for index, profile in enumerate(profiles):
                    try:
                        entries.extend(
                            await _run_profile(
                                profile,
                                browser,
                                store,
                                config,
                                seen_in_run,
                                limit_override=limit,
                                dry_run=dry_run,
                            )
                        )
                    except SessionExpiredError:
                        raise
                    except Exception:  # noqa: BLE001 - continue with next profile
                        logger.exception("Error running profile '%s' — continuing.", profile.name)

                    if index < len(profiles) - 1 and not dry_run:
                        await asyncio.sleep(random.uniform(5.0, 12.0))

                if dry_run:
                    preview = _format_digest_entries(entries) if entries else "(no new jobs)"
                    preview_path = Path("logs") / "digest_preview.txt"
                    preview_path.parent.mkdir(exist_ok=True)
                    preview_path.write_text(preview, encoding="utf-8")
                    print("\n" + preview + "\n")
                    logger.info(
                        "Dry run complete: %d new job(s); preview at %s (nothing sent or marked seen).",
                        len(entries), preview_path,
                    )
                    return 0

                if not entries:
                    logger.info("No new jobs passed the filters tonight.")
                    return 0

                try:
                    messages = await send_jobs_digest(config.telegram, entries)
                except Exception:  # noqa: BLE001 - keep jobs unseen for retry
                    logger.exception("Telegram digest failed; jobs left unseen for the next run.")
                    return 1

                for profile_name, _job, job_id in entries:
                    await store.mark_seen(job_id, profile_name)

                logger.info(
                    "Done: %d new job(s) sent in %d Telegram message(s).",
                    len(entries), messages,
                )
                return 0

    except SessionExpiredError as exc:
        logger.error("%s (%s)", SESSION_EXPIRED_MESSAGE, exc)
        if not dry_run:
            await _send_alert(config, SESSION_EXPIRED_MESSAGE)
        return 2
    except Exception:  # noqa: BLE001 - top-level guard for cron logs
        logger.exception("Jobwatch run failed.")
        return 1
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        finally:
            lock.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobwatch-linkedin",
        description="Search LinkedIn with a saved session and send new jobs to Telegram.",
    )
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="scrape and print the digest preview without sending or marking jobs seen",
    )
    parser.add_argument(
        "--limit", type=int, default=None,
        help="cap the number of results per profile (useful for a first test)",
    )
    parser.add_argument(
        "--profile", default=None,
        help="only run profiles whose name contains this text (e.g. voip)",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    setup_logging()
    args = build_parser().parse_args(argv)
    return asyncio.run(
        run(
            args.config,
            dry_run=args.dry_run,
            limit=args.limit,
            profile_filter=args.profile,
        )
    )


if __name__ == "__main__":
    sys.exit(main())
