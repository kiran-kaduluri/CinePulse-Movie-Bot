import logging
import os
import re
import time
from dataclasses import dataclass
from urllib.parse import urljoin
import httpx
import psycopg
from bs4 import BeautifulSoup
from app.scrapers.base import fetch_url_cffi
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

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}


@dataclass
class CatalogMovie:
    title: str
    city: str
    platform: str
    url: str


_CATALOG_CACHE: dict[str, tuple[float, list[CatalogMovie]]] = {}
CACHE_TTL_SECONDS = 900  # Refresh every 15 minutes


def _load_bms_from_db(city_slug: str) -> list[CatalogMovie]:
    db_url = os.getenv("DATABASE_URL")
    if not db_url or not db_url.startswith("postgres"):
        return []
    city_label = SUPPORTED_CITIES.get(city_slug, city_slug.title())
    try:
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT title, url FROM catalog_movies
                    WHERE city_slug = %s AND platform = 'BMS'
                    ORDER BY updated_at DESC
                    """,
                    (city_slug,),
                )
                return [
                    CatalogMovie(title=row[0], city=city_label, platform="BMS", url=row[1])
                    for row in cur.fetchall()
                ]
    except Exception as exc:
        logger.warning("DB fallback read failed for %s: %s", city_slug, exc)
        return []


def _is_valid_district_movie_url(clean_url: str) -> bool:
    low = clean_url.lower().rstrip("/")
    if "district.in/movies/" not in low:
        return False
    tail = low.split("/movies/", 1)[1].strip("/")
    if not tail or tail in SUPPORTED_CITIES:
        return False
    if "-movie-tickets" in tail:
        return True
    parts = [p for p in tail.split("/") if p]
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


def _extract_hrefs_from_html(html: str, base_url: str, platform: str, city_slug: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    hrefs: list[str] = []
    for a in soup.find_all("a", href=True):
        hrefs.append(urljoin(base_url, a["href"]))

    if platform == "BMS":
        # Matches both /movies/<slug>/ET00XXXXXX and /movies/<city>/<slug>/ET00XXXXXX
        pattern = re.compile(r"/movies/(?:[^/\"'\s<>]+/)?([a-z0-9-]+)/(ET00\d+)", re.I)
        for m in pattern.finditer(html):
            slug, code = m.group(1), m.group(2).upper()
            hrefs.append(f"https://in.bookmyshow.com/movies/{city_slug}/{slug}/{code}")

    elif platform == "DISTRICT":
        for m in re.finditer(r"(/movies/[a-z0-9-]+-movie-tickets[^\"'\s<>]*)", html, re.I):
            hrefs.append(urljoin("https://www.district.in", m.group(1)))

    return hrefs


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
    """Fetch upcoming & running movies across BMS (curl_cffi) and District (httpx)."""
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
        ("DISTRICT", "https://www.district.in/movies"),
    ]

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=20) as client:
        for platform, scan_url in urls_to_scan:
            try:
                if platform == "BMS":
                    status, final_url, html = await fetch_url_cffi(scan_url, timeout=20)
                else:
                    resp = await client.get(scan_url)
                    status, final_url, html = resp.status_code, str(resp.url), resp.text

                if status != 200:
                    logger.warning("Catalog scan HTTP %s for %s", status, scan_url)
                    continue

                hrefs = _extract_hrefs_from_html(html, final_url, platform, city_slug)
                _extract_links_from_hrefs(hrefs, platform, city_slug, discovered)
            except Exception as exc:
                logger.warning("Catalog scan failed for %s: %s", scan_url, exc)

    has_bms = any(m.platform == "BMS" for m in discovered.values())
    if not has_bms:
        for m in _load_bms_from_db(city_slug):
            key = f"BMS:{m.title.lower()}"
            if key not in discovered:
                discovered[key] = m

    results = _interleave_platforms(list(discovered.values()))
    if results:
        _CATALOG_CACHE[city_slug] = (now, results)
    return results


async def search_live_movie(city_slug: str, movie_query: str) -> list[CatalogMovie]:
    """Search cached catalog first; if not found, force-refresh city & Hyderabad catalogs."""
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
    for target_city in dict.fromkeys([city_slug, "hyderabad"]):
        movies = await fetch_city_movies(target_city, force_refresh=(target_city == city_slug))
        for m in movies:
            if _matches_query(m.title):
                key = f"{m.platform}:{m.title.lower()}"
                if key not in discovered:
                    discovered[key] = m

    return _interleave_platforms(list(discovered.values()))


def search_cached_movies(query: str) -> list[CatalogMovie]:
    """Search across all cached cities for inline query autocomplete."""
    q = query.lower().strip()
    matches: list[CatalogMovie] = []
    for _, movies in _CATALOG_CACHE.values():
        for m in movies:
            if not q or q in m.title.lower() or q in m.city.lower() or q in m.platform.lower():
                matches.append(m)
    return matches[:15]
