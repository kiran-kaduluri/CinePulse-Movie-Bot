import re
from datetime import datetime
from urllib.parse import urlparse
import httpx
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from app.scrapers.base import BaseScraper
from app.scrapers.bms import BMSScraper
from app.scrapers.district import DistrictScraper


def resolve_short_url(url: str) -> str:
    """Expand link.district.in short redirect URLs to their full district.in/movies/... URL."""
    if "link.district.in" in url.lower():
        try:
            resp = httpx.get(url, follow_redirects=True, timeout=12)
            return str(resp.url)
        except Exception:
            pass
    return url


def detect_platform(url: str) -> str:
    """Identify ticketing platform from URL domain."""
    lower = url.lower()
    if "bookmyshow.com" in lower:
        return "BMS"
    if "district.in" in lower:
        return "DISTRICT"
    raise ValueError("Unsupported URL! Please send a valid BookMyShow or District movie link.")


def extract_movie_name(url: str) -> str:
    """Extract a readable movie title directly from a BMS or District URL."""
    url = resolve_short_url(url)
    path = urlparse(url).path.strip("/")
    segments = [seg for seg in path.split("/") if seg]

    # BMS format: movies/<city>/<movie-slug>/ET00... or buytickets/<movie-slug>-<city>/...
    for i, seg in enumerate(segments):
        if seg.upper().startswith("ET00") and i > 0:
            slug = segments[i - 1]
            return slug.replace("-", " ").title()

    if "buytickets" in segments:
        idx = segments.index("buytickets")
        if idx + 1 < len(segments):
            slug = re.sub(r"-[a-z]+$", "", segments[idx + 1])
            return slug.replace("-", " ").title()

    # District format: movies/<movie-slug>-movie-tickets-in-<city>...
    if "movies" in segments:
        idx = segments.index("movies")
        if idx + 1 < len(segments):
            slug = segments[idx + 1].split("-movie-tickets")[0]
            return slug.replace("-", " ").title()

    return "Movie"


async def fetch_movie_release_date(url: str) -> str | None:
    """Scrape the movie's release date (e.g. '18 Dec, 2026') and return YYYYMMDD."""
    url = resolve_short_url(url)
    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        )
        page = await context.new_page()
        await BaseScraper.optimize_page(page)
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
            await page.wait_for_timeout(1500)
            body = await page.inner_text("body")

            m1 = re.search(r"\b(\d{1,2}\s+[A-Za-z]{3},?\s+20\d{2})\b", body)
            if m1:
                clean = m1.group(1).replace(",", "")
                dt = datetime.strptime(clean, "%d %b %Y")
                return dt.strftime("%Y%m%d")

            m2 = re.search(r"\b([A-Za-z]{3}\s+\d{1,2},?\s+20\d{2})\b", body)
            if m2:
                clean = m2.group(1).replace(",", "")
                dt = datetime.strptime(clean, "%b %d %Y")
                return dt.strftime("%Y%m%d")
        except Exception:
            pass
        finally:
            await browser.close()
    return None


def get_scraper(platform: str) -> BaseScraper:
    """Return the matching Strategy implementation."""
    if platform == "BMS":
        return BMSScraper()
    if platform == "DISTRICT":
        return DistrictScraper()
    raise ValueError(f"No scraper registered for platform: {platform}")