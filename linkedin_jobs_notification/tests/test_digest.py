"""Tests for the nightly digest, chunking, title filters and Telegram sending."""
import httpx
import pytest
import respx

from linkedin_scraper.models.job import Job

from config import FilterConfig, TelegramConfig
from main import _title_allowed
from notifier import (
    _MAX_MESSAGE_LENGTH,
    _chunk_text,
    _format_digest_entries,
    send_jobs_digest,
)

TELEGRAM_CONFIG = TelegramConfig(bot_token="bot123:TOKEN", chat_id="12345")


def _job(title="Senior Software Engineer", company="Acme", location="Remote, Europe", url="https://www.linkedin.com/jobs/view/1"):
    return Job(
        linkedin_url=url,
        job_title=title,
        company=company,
        location=location,
        posted_date="1 day ago",
    )


ENTRIES = [
    ("Senior Software Engineer", _job()),
    ("VoIP Engineer", _job(title="VoIP Engineer (SIP)", company="Telco", url="https://www.linkedin.com/jobs/view/2")),
    ("Senior Software Engineer", _job(title="Senior C++ Engineer", company="Globex", url="https://www.linkedin.com/jobs/view/3")),
]


def test_digest_contains_groups_titles_and_links():
    text = _format_digest_entries(ENTRIES, date_str="Mon 14 Dec 2026")
    assert "3 new jobs" in text
    assert "Senior Software Engineer" in text
    assert "VoIP Engineer" in text
    assert "Telco" in text
    assert "https://www.linkedin.com/jobs/view/2" in text
    # MarkdownV2 escaping
    assert "C\\+\\+ Engineer" in text
    # Profile count parentheses must be escaped for MarkdownV2
    assert "\\(2\\)" in text and "\\(1\\)" in text


def test_digest_empty_returns_empty_string():
    assert _format_digest_entries([]) == ""


def test_chunk_text_respects_limit_and_keeps_all_lines():
    lines = [f"• *Senior Software Engineer {i}* — Acme · Remote, Europe\n  [Open on LinkedIn](https://www.linkedin.com/jobs/view/{i})" for i in range(200)]
    text = "\n".join(lines)
    chunks = _chunk_text(text, _MAX_MESSAGE_LENGTH)
    assert len(chunks) > 1
    assert all(0 < len(chunk) <= _MAX_MESSAGE_LENGTH for chunk in chunks)
    combined = "\n".join(chunks)
    for line in lines:
        assert line in combined


def test_chunk_text_short_text_single_chunk():
    assert _chunk_text("hello", 4096) == ["hello"]


@pytest.mark.asyncio
@respx.mock
async def test_send_digest_sends_chunks():
    url = f"https://api.telegram.org/bot{TELEGRAM_CONFIG.bot_token}/sendMessage"
    route = respx.post(url).mock(return_value=httpx.Response(200, json={"ok": True}))

    many = [("VoIP Engineer", _job(title=f"VoIP Engineer {i}", url=f"https://www.linkedin.com/jobs/view/{i}")) for i in range(120)]
    async with httpx.AsyncClient() as client:
        sent = await send_jobs_digest(TELEGRAM_CONFIG, many, client=client, date_str="Mon 14 Dec 2026")

    assert sent > 1
    assert route.call_count == sent


@pytest.mark.asyncio
@respx.mock
async def test_send_digest_raises_on_telegram_error():
    url = f"https://api.telegram.org/bot{TELEGRAM_CONFIG.bot_token}/sendMessage"
    respx.post(url).mock(return_value=httpx.Response(400, json={"ok": False}))
    async with httpx.AsyncClient() as client:
        with pytest.raises(httpx.HTTPStatusError):
            await send_jobs_digest(TELEGRAM_CONFIG, ENTRIES, client=client)


FILTERS = FilterConfig(
    include_titles=["engineer", "developer", "voip", "sip", "software", "backend"],
    exclude_titles=["sales", "support", "manager", "junior", "qa", "frontend"],
)


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Senior Software Engineer", True),
        ("Senior Backend Engineer", True),
        ("VoIP Engineer (SIP)", True),
        ("SIP Engineer", True),
        ("Sales Engineer", False),
        ("VoIP Support Engineer", False),
        ("Engineering Manager", False),
        ("Junior Software Engineer", False),
        ("QA Engineer", False),
        ("Frontend Engineer", False),
        ("Product Designer", False),
    ],
)
def test_title_filter(title, expected):
    assert _title_allowed(title, FILTERS) is expected
