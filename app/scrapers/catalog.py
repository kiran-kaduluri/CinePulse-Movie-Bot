import logging
import re
import time
from dataclasses import dataclass
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from app.scrapers.base import BaseScraper
from app.scrapers.factory import extract_movie_name

logger = logging.getLogger(__name__)

SUPPORTED_CITIES = {
    "kakinada": "Kakinada",
    "hyderabad": "Hyderabad",
    "visakhapatnam": "Visakhapatnam",
    "vijayawada": "Vijayawada",
    "bengaluru": "Bengaluru",
    "chennai": "Chennai",
}


@dataclass
class CatalogMovie:
    title: str
    city: str
    platform: str
    url: str


_CATALOG_CACHE: dict[str, tuple[float, list[CatalogMovie]]] = {}
CACHE_TTL_SECONDS = 900  # Refresh every 15 minutes


def _is_valid_district_movie_url(clean_url: str) -> bool:
    low = clean_url.lower().rstrip("/")
    if "district.in/movies/" not in low:
        return False
    tail = low.split("/movies/", 1)[1].strip("/")
    if not tail or tail in SUPPORTED_CITIES:
        return False
    parts = [p for p in tail.split("/") if p]
    if "-movie-tickets" in tail:
        return True
    if len(parts) >= 2 and parts[0] in SUPPORTED_CITIES and len(parts[1]) > 2:
        return True
    return False


def _extract_links_from_hrefs(
    hrefs: list[str], platform: str, city_slug: str, discovered: dict[str, CatalogMovie]
) -> None:
    city_label = SUPPORTED_CITIES.get(city_slug, city_slug.title())

    for href in hrefs:
        clean_url = href.split("?")[0].rstrip("/")
        if platform == "BMS" and re.search(r"/movies/[^/]+/[^/]+/ET00\d+", clean_url, re.I):
            title = extract_movie_name(clean_url)
            key = f"BMS:{title.lower()}"
            if key not in discovered and title != "Movie":
                discovered[key] = CatalogMovie(
                    title=title, city=city_label, platform="BMS", url=clean_url
                )
        elif platform == "DISTRICT" and _is_valid_district_movie_url(clean_url):
            title = extract_movie_name(clean_url)
            key = f"DISTRICT:{title.lower()}"
            if key not in discovered and title != "Movie":
                discovered[key] = CatalogMovie(
                    title=title, city=city_label, platform="DISTRICT", url=clean_url
                )


def _interleave_platforms(movies: list[CatalogMovie]) -> list[CatalogMovie]:
    """Mix BMS and DISTRICT movies evenly so both appear in top Telegram buttons."""
    bms = [m for m in movies if m.platform == "BMS"]
    dist = [m for m in movies if m.platform == "DISTRICT"]
    mixed: list[CatalogMovie] = []
    for i in range(max(len(bms), len(dist))):
        if i < len(bms):
            mixed.append(bms[i])
        if i < len(dist):
            mixed.append(dist[i])
    return mixed


async def fetch_city_movies(city_slug: str, force_refresh: bool = False) -> list[CatalogMovie]:
    """Fetch upcoming & running movies across BMS and District."""
    city_slug = city_slug.lower().strip()
    now = time.time()

    if not force_refresh and city_slug in _CATALOG_CACHE:
        cached_at, movies = _CATALOG_CACHE[city_slug]
        if now - cached_at < CACHE_TTL_SECONDS and movies:
            return movies

    discovered: dict[str, CatalogMovie] = {}
    urls_to_scan = [
        ("BMS", f"https://in.bookmyshow.com/explore/upcoming-movies-{city_slug}"),
        ("BMS", f"https://in.bookmyshow.com/explore/movies-{city_slug}"),
        ("DISTRICT", f"https://www.district.in/movies/{city_slug}"),
    ]

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 768},
        )
        page = await context.new_page()
        await BaseScraper.optimize_page(page)

        for platform, scan_url in urls_to_scan:
            try:
                await page.goto(scan_url, wait_until="domcontentloaded", timeout=25000)
                await page.wait_for_timeout(2500 if platform == "DISTRICT" else 1800)
                for _ in range(4):
                    await page.mouse.wheel(0, 1800)
                    await page.wait_for_timeout(700)

                hrefs = await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
                _extract_links_from_hrefs(hrefs, platform, city_slug, discovered)
            except Exception as exc:
                logger.warning("Catalog scan failed for %s: %s", scan_url, exc)

        await browser.close()

    results = _interleave_platforms(list(discovered.values()))
    if results:
        _CATALOG_CACHE[city_slug] = (now, results)
    return results


async def search_live_movie(city_slug: str, movie_query: str) -> list[CatalogMovie]:
    """Search cached catalog first; if not found, focus BMS/District input boxes and search."""
    city_slug = city_slug.lower().strip()
    raw_words = [w for w in re.findall(r"[a-z0-9]+", movie_query.lower()) if len(w) > 1 or w.isdigit()]
    num_map = {"2": "two", "two": "2", "3": "three", "three": "3", "4": "four", "four": "4"}

    def _matches_query(title: str) -> bool:
        t_lower = title.lower()
        for w in raw_words:
            alt = num_map.get(w)
            if w not in t_lower and (not alt or alt not in t_lower):
                return False
        return bool(raw_words)

    cached = await fetch_city_movies(city_slug)
    local_hits = [m for m in cached if _matches_query(m.title)]
    if local_hits:
        return local_hits

    discovered: dict[str, CatalogMovie] = {}

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 768},
        )
        page = await context.new_page()
        await BaseScraper.optimize_page(page)

        for target_city in dict.fromkeys([city_slug, "hyderabad"]):
            try:
                await page.goto(
                    f"https://in.bookmyshow.com/explore/home/{target_city}",
                    wait_until="domcontentloaded",
                    timeout=25000,
                )
                await page.wait_for_timeout(1500)

                trigger = page.locator("text=/Search for Movies/i").first
                if await trigger.is_visible():
                    await trigger.click()
                    await page.wait_for_timeout(1000)

                search_input = page.locator("input[placeholder*='Search' i], input[type='text']").first
                if await search_input.is_visible():
                    await search_input.click()
                    await search_input.fill(movie_query.strip())
                    await page.wait_for_timeout(2200)

                    hrefs = await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
                    _extract_links_from_hrefs(hrefs, "BMS", city_slug, discovered)

                if any(_matches_query(m.title) for m in discovered.values()):
                    break
            except Exception as exc:
                logger.warning("BMS live search failed for %s: %s", target_city, exc)

        try:
            await page.goto(f"https://www.district.in/movies/{city_slug}", wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(2000)

            dist_input = page.locator("input[placeholder*='Search' i]").first
            if await dist_input.is_visible():
                await dist_input.click()
                await dist_input.fill(movie_query.strip())
                await page.wait_for_timeout(2200)

            hrefs = await page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
            _extract_links_from_hrefs(hrefs, "DISTRICT", city_slug, discovered)
        except Exception as exc:
            logger.warning("District live search failed: %s", exc)

        await browser.close()

    return _interleave_platforms([m for m in discovered.values() if _matches_query(m.title)])


def search_cached_movies(query: str) -> list[CatalogMovie]:
    """Search across all cached cities for inline query autocomplete."""
    q = query.lower().strip()
    matches: list[CatalogMovie] = []
    for _, movies in _CATALOG_CACHE.values():
        for m in movies:
            if not q or q in m.title.lower() or q in m.city.lower() or q in m.platform.lower():
                matches.append(m)
    return matches[:15]