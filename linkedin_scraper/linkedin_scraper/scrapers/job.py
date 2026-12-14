"""
Job scraper for LinkedIn.

Extracts job posting information from LinkedIn job pages.
"""
import logging
import re
from typing import Optional
from playwright.async_api import Page

from ..models.job import Job
from ..core.exceptions import ProfileNotFoundError
from ..callbacks import ProgressCallback, SilentCallback
from .base import BaseScraper

logger = logging.getLogger(__name__)

# The 2026 LinkedIn job page uses hashed CSS classes and has no <h1>.
# These regexes work across the account's UI language (EN/PT + common EU ones).
_DATE_SEG_RE = re.compile(
    r"(?:há\s+\d+\s+\w+|hace\s+\d+\s+\w+|il y a\s+\d+\s+\w+|vor\s+\d+\s+\w+"
    r"|\d+\s+\w+\s+(?:ago|temu|geleden|fa)|reposted|publicado|publicada"
    r"|posted[^·•]{0,20})",
    re.IGNORECASE,
)
_APPLICANT_RE = re.compile(
    r"(?:\d[\d.,]*\s*(?:candidaturas?|candidatos?|applicants?|applied|people clicked"
    r"|postulantes?|bewerber(?:innen)?|candidats?|candidati|sollicitanten)"
    r"|early applicant|be an early applicant)",
    re.IGNORECASE,
)


class JobScraper(BaseScraper):
    """
    Scraper for LinkedIn job postings.
    
    Example:
        async with BrowserManager() as browser:
            scraper = JobScraper(browser.page)
            job = await scraper.scrape("https://www.linkedin.com/jobs/view/123456/")
            print(job.to_json())
    """
    
    def __init__(self, page: Page, callback: Optional[ProgressCallback] = None):
        """
        Initialize job scraper.
        
        Args:
            page: Playwright page object
            callback: Optional progress callback
        """
        super().__init__(page, callback or SilentCallback())
    
    async def scrape(self, linkedin_url: str) -> Job:
        """
        Scrape a LinkedIn job posting.
        
        Args:
            linkedin_url: URL of the LinkedIn job posting
            
        Returns:
            Job object with scraped data
            
        Raises:
            ProfileNotFoundError: If job posting not found
        """
        logger.info(f"Starting job scraping: {linkedin_url}")
        await self.callback.on_start("Job", linkedin_url)
        
        # Navigate to job page
        await self.navigate_and_wait(linkedin_url)
        await self.callback.on_progress("Navigated to job page", 10)
        
        # Check if page exists
        await self.check_rate_limit()
        
        # Extract job details
        job_title = await self._get_job_title()
        await self.callback.on_progress(f"Got job title: {job_title}", 20)
        
        company = await self._get_company()
        await self.callback.on_progress("Got company name", 30)
        
        location = await self._get_location()
        await self.callback.on_progress("Got location", 40)
        
        posted_date = await self._get_posted_date()
        await self.callback.on_progress("Got posted date", 50)
        
        applicant_count = await self._get_applicant_count()
        await self.callback.on_progress("Got applicant count", 60)
        
        job_description = await self._get_description()
        await self.callback.on_progress("Got job description", 80)
        
        company_url = await self._get_company_url()
        await self.callback.on_progress("Got company URL", 90)
        
        # Create job object
        job = Job(
            linkedin_url=linkedin_url,
            job_title=job_title,
            company=company,
            company_linkedin_url=company_url,
            location=location,
            posted_date=posted_date,
            applicant_count=applicant_count,
            job_description=job_description
        )
        
        await self.callback.on_progress("Scraping complete", 100)
        await self.callback.on_complete("Job", job)
        
        logger.info(f"Successfully scraped job: {job_title}")
        return job
    
    async def _page_title_parts(self) -> tuple[Optional[str], Optional[str]]:
        """Parse 'Job Title | Company | LinkedIn' from the browser tab title."""
        try:
            doc_title = (await self.page.title()).strip()
        except Exception:
            return None, None
        if not doc_title:
            return None, None
        parts = [p.strip() for p in re.split(r"\s+\|\s+", doc_title)]
        if parts and parts[-1].lower() == "linkedin":
            parts = parts[:-1]
        if len(parts) >= 2:
            return parts[0] or None, parts[1] or None
        return None, None

    async def _header_lines(self) -> list[str]:
        """First text lines of the job top card (works with hashed classes)."""
        try:
            return await self.page.evaluate(
                r"""() => {
                    const main = document.querySelector('main');
                    if (!main) return [];
                    return (main.innerText || '').split('\n')
                        .map(s => s.replace(/\s+/g, ' ').trim())
                        .filter(Boolean).slice(0, 25);
                }"""
            )
        except Exception:
            return []

    async def _header_segments(self) -> list[str]:
        """Split the header line that uses '·' separators (location · date · applicants)."""
        for line in await self._header_lines():
            if "·" in line or "•" in line:
                segments = [s.strip() for s in re.split(r"\s*[·•]\s*", line) if s.strip()]
                if len(segments) >= 2:
                    return segments
        return []

    async def _get_job_title(self) -> Optional[str]:
        """Extract the job title: h1 in the old UI, tab title in the new UI."""
        try:
            h1 = self.page.locator("h1")
            if await h1.count() > 0:
                title = (await h1.first.inner_text()).strip()
                if title:
                    return title
        except Exception:
            pass
        title, _ = await self._page_title_parts()
        return title

    async def _get_company(self) -> Optional[str]:
        """Extract company name from company link, falling back to the tab title."""
        try:
            company_links = await self.page.locator('a[href*="/company/"]').all()
            for link in company_links:
                try:
                    text = (await link.inner_text()).strip()
                except Exception:
                    continue
                if text and len(text) > 1 and not text.startswith("logo"):
                    return text
        except Exception:
            pass
        _, company = await self._page_title_parts()
        return company
    
    async def _get_company_url(self) -> Optional[str]:
        """Extract company LinkedIn URL."""
        try:
            company_link = self.page.locator('a[href*="/company/"]').first
            if await company_link.count() > 0:
                href = await company_link.get_attribute('href')
                if href:
                    if '?' in href:
                        href = href.split('?')[0]
                    if not href.startswith('http'):
                        href = f"https://www.linkedin.com{href}"
                    return href
        except:
            pass
        return None
    
    async def _get_location(self) -> Optional[str]:
        """Extract job location from the top-card line (localised, classless UI)."""
        segments = await self._header_segments()
        for segment in segments:
            low = segment.lower()
            if _DATE_SEG_RE.search(segment) or _APPLICANT_RE.search(segment):
                continue
            if "," in segment or any(
                key in low
                for key in ("remote", "hybrid", "on-site", "onsite", "híbrido", "remoto", "teletrabalho")
            ):
                return segment
        if segments:
            return segments[0]

        # Fallback: first line that looks like a place and is not chrome UI text.
        for line in await self._header_lines():
            low = line.lower()
            if len(line) < 100 and ("," in line or "remote" in low):
                if not any(k in low for k in ("candidat", "applicant", "notifica", "vaga")):
                    return line
        return None

    async def _get_posted_date(self) -> Optional[str]:
        """Extract the relative posted date (any of EN/PT/ES/FR/DE/IT/NL/PL)."""
        for line in await self._header_lines():
            match = _DATE_SEG_RE.search(line)
            if match:
                return match.group(0).strip(" ·•")
        return None

    async def _get_applicant_count(self) -> Optional[str]:
        """Extract applicant count in the account's UI language."""
        for line in await self._header_lines():
            match = _APPLICANT_RE.search(line)
            if match:
                return match.group(0).strip(" ·•")
        return None

    async def _get_description(self) -> Optional[str]:
        """Extract the job description (old article layout or the 2026 text layout)."""
        try:
            about_heading = self.page.locator('h2:has-text("About the job")').first
            if await about_heading.count() > 0:
                article = about_heading.locator('xpath=ancestor::article[1]')
                if await article.count() > 0:
                    description = await article.inner_text()
                    return description.strip()

            article = self.page.locator('article').first
            if await article.count() > 0:
                description = await article.inner_text()
                return description.strip()
        except Exception:
            pass

        # New UI: take the text after the localised "About the job" heading
        # and stop before the company section.
        try:
            text = await self.page.evaluate(
                r"""() => {
                    const main = document.querySelector('main');
                    if (!main) return null;
                    const text = main.innerText || '';
                    const re = /(?:^|\n)\s*(sobre a vaga|about the job|descripci[oó]n del puesto|descripci[oó]n del empleo|acerca del puesto|à propos du poste|a propos du poste|über die stelle|uber die stelle|descrizione del lavoro|over de functie|o stanowisku|om jobbet|o wakacie)\s*\n/i;
                    const m = text.match(re);
                    if (!m) return null;
                    let rest = text.slice(m.index + m[0].length);
                    const stop = rest.search(/\n\s*(sobre a empresa|about the company|sobre la empresa|à propos de l'entreprise|a propos de l'entreprise|über das unternehmen|uber das unternehmen|set alert|ativar alerta|ative um alerta|vagas semelhantes|similar jobs|mais vagas|more jobs|pessoas que você pode contatar|people you can contact)\b/i);
                    if (stop > 0) rest = rest.slice(0, stop);
                    rest = rest.trim();
                    return rest ? rest.slice(0, 20000) : null;
                }"""
            )
            if text and len(text.strip()) > 50:
                return text.strip()
        except Exception:
            pass
        return None
