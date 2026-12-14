"""Telegram notification sender for new LinkedIn job postings."""
import asyncio
import logging
from datetime import datetime
from typing import List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from linkedin_scraper.models.job import Job

from config import TelegramConfig

logger = logging.getLogger(__name__)

_TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"

# Maximum message length enforced by Telegram (4096 chars for regular messages)
_MAX_MESSAGE_LENGTH = 4096

# One entry in a digest: (search profile name, scraped job)
DigestEntry = Tuple[str, Job]


def _escape(text: str) -> str:
    """Escape Telegram MarkdownV2 special characters in plain text segments."""
    # Characters that must be escaped in MarkdownV2 outside links/code
    special = r"\_*[]()~`>#+-=|{}.!"
    return "".join(f"\\{ch}" if ch in special else ch for ch in text)


def _link_url(url: str) -> str:
    """Escape a URL for use inside a MarkdownV2 [text](url) link."""
    return url.replace("\\", "\\\\").replace(")", "\\)")


def _local_date() -> str:
    try:
        now = datetime.now(ZoneInfo("Europe/Lisbon"))
    except ZoneInfoNotFoundError:  # pragma: no cover - only if tzdata is missing
        now = datetime.now()
    return now.strftime("%a %d %b %Y")


def _format_job_message(job: Job, profile_name: str) -> str:
    """Render a single job posting as a Telegram MarkdownV2-safe message."""
    lines = [
        f"*New job alert* — {_escape(profile_name)}",
        "",
    ]

    if job.job_title:
        lines.append(f"*{_escape(job.job_title)}*")
    if job.company:
        lines.append(f"Company: {_escape(job.company)}")
    if job.location:
        lines.append(f"Location: {_escape(job.location)}")
    if job.posted_date:
        lines.append(f"Posted: {_escape(job.posted_date)}")
    if job.applicant_count:
        lines.append(f"Applicants: {_escape(job.applicant_count)}")

    lines.extend(["", f"[View on LinkedIn]({job.linkedin_url})"])
    return "\n".join(lines)


def _format_digest_entries(entries: Sequence[DigestEntry], date_str: Optional[str] = None) -> str:
    """Render all new jobs of one run as a single MarkdownV2 digest."""
    if not entries:
        return ""

    date_str = date_str or _local_date()
    count = len(entries)
    lines = [
        f"*Jobwatch* — {_escape(str(count))} new job{'s' if count != 1 else ''}",
        f"_{_escape(date_str)}_",
    ]

    # Group by profile while preserving the order profiles were configured in.
    # Entries are (profile_name, job) or (profile_name, job, job_id).
    groups: dict[str, List[Job]] = {}
    for entry in entries:
        profile_name, job = entry[0], entry[1]
        groups.setdefault(profile_name, []).append(job)

    for profile_name, jobs in groups.items():
        lines.append("")
        lines.append(f"*{_escape(profile_name)}* \\({_escape(str(len(jobs)))}\\)")
        for job in jobs:
            title = _escape(job.job_title or "Untitled role")
            meta = " · ".join(
                _escape(part) for part in (job.company, job.location) if part
            )
            line = f"• *{title}*"
            if meta:
                line += f" — {meta}"
            lines.append(line)

            details = []
            if job.posted_date:
                details.append(_escape(job.posted_date))
            if job.applicant_count:
                details.append(_escape(job.applicant_count))
            suffix = f" · {' · '.join(details)}" if details else ""
            lines.append(
                f"  [Open on LinkedIn]({_link_url(job.linkedin_url)}){suffix}"
            )

    return "\n".join(lines)


def _chunk_text(text: str, limit: int = _MAX_MESSAGE_LENGTH) -> List[str]:
    """Split *text* into chunks of at most *limit* characters.

    Splits on blank lines first, then on single lines, so Markdown entities
    (bold/links) usually stay intact.
    """
    if len(text) <= limit:
        return [text]

    chunks: List[str] = []
    current = ""
    for block in text.split("\n\n"):
        candidate = block if not current else f"{current}\n\n{block}"
        if len(candidate) <= limit:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        # A single block can still be too long: split it on line boundaries.
        remaining = block
        while len(remaining) > limit:
            cut = remaining.rfind("\n", 0, limit)
            if cut <= 0:
                cut = limit
            chunks.append(remaining[:cut])
            remaining = remaining[cut:].lstrip("\n")
        current = remaining

    if current:
        chunks.append(current)
    return chunks


async def _post_message(
    config: TelegramConfig,
    payload: dict,
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    """POST one message to Telegram, retrying transient failures."""
    url = _TELEGRAM_API.format(token=config.bot_token)

    async def _post(c: httpx.AsyncClient) -> None:
        last_exc: Optional[Exception] = None
        for attempt in range(3):
            try:
                response = await c.post(url, json=payload)
                if response.status_code >= 500 or response.status_code == 429:
                    response.raise_for_status()
                response.raise_for_status()
                return
            except (httpx.RequestError, httpx.HTTPStatusError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # Don't retry client errors such as bad token/chat id.
                if isinstance(exc, httpx.HTTPStatusError) and status is not None and 400 <= status < 500 and status != 429:
                    raise
                last_exc = exc
                if attempt < 2:
                    logger.warning("Telegram send failed (%s); retrying…", exc)
                    await asyncio.sleep(2 * (attempt + 1))
        if last_exc:
            raise last_exc

    if client is not None:
        await _post(client)
    else:
        async with httpx.AsyncClient(timeout=20) as c:
            await _post(c)


async def send_text(
    config: TelegramConfig,
    text: str,
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    """Send a plain-text Telegram message (used for session/alerts)."""
    await _post_message(
        config,
        {
            "chat_id": config.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        },
        client=client,
    )


async def send_jobs_digest(
    config: TelegramConfig,
    entries: Sequence[DigestEntry],
    client: Optional[httpx.AsyncClient] = None,
    date_str: Optional[str] = None,
) -> int:
    """Send all new jobs as one (or a few chunked) MarkdownV2 Telegram message(s).

    Returns the number of messages sent. Raises if any chunk fails so the
    caller can leave the jobs unseen and retry on the next run.
    """
    message = _format_digest_entries(entries, date_str)
    if not message:
        return 0
    chunks = _chunk_text(message, _MAX_MESSAGE_LENGTH)
    sent = 0
    for chunk in chunks:
        await _post_message(
            config,
            {
                "chat_id": config.chat_id,
                "text": chunk,
                "parse_mode": "MarkdownV2",
                "disable_web_page_preview": True,
            },
            client=client,
        )
        sent += 1
    logger.info("Telegram digest sent in %d message(s) covering %d job(s).", sent, len(entries))
    return sent


async def send_job_notification(
    config: TelegramConfig,
    job: Job,
    profile_name: str,
    client: Optional[httpx.AsyncClient] = None,
) -> None:
    """Send a Telegram notification for a single new job posting.

    Kept for backwards compatibility and unit tests; the nightly run uses
    :func:`send_jobs_digest` instead.
    """
    message = _format_job_message(job, profile_name)
    if len(message) > _MAX_MESSAGE_LENGTH:
        message = message[: _MAX_MESSAGE_LENGTH - 3] + "\\.\\.\\."

    await _post_message(
        config,
        {
            "chat_id": config.chat_id,
            "text": message,
            "parse_mode": "MarkdownV2",
            "disable_web_page_preview": False,
        },
        client=client,
    )
    logger.info(
        "Telegram notification sent for job '%s' (profile: %s).",
        job.job_title or job.linkedin_url,
        profile_name,
    )
