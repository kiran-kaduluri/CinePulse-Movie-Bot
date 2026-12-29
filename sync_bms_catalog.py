import asyncio
import os
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from dotenv import load_dotenv
import psycopg

from app.scrapers.base import fetch_url_cffi
from app.scrapers.factory import extract_movie_name

load_dotenv()

CITIES = ["kakinada", "hyderabad", "visakhapatnam", "vijayawada", "bengaluru", "chennai"]


def parse_bms_movies(html: str, base_url: str, city_slug: str) -> list[tuple[str, str, str, str]]:
    seen: set[str] = set()
    rows: list[tuple[str, str, str, str]] = []

    # Matches both /movies/<slug>/ET00XXXXXX and /movies/<city>/<slug>/ET00XXXXXX
    pattern = re.compile(r"/movies/(?:[^/\"'\s<>]+/)?([a-z0-9-]+)/(ET00\d+)", re.I)

    for m in pattern.finditer(html):
        slug, code = m.group(1), m.group(2).upper()
        title = slug.replace("-", " ").title()
        full_url = f"https://in.bookmyshow.com/movies/{city_slug}/{slug}/{code}"
        key = title.lower()
        if title and key not in seen:
            seen.add(key)
            rows.append((city_slug, "BMS", title, full_url))

    return rows

async def sync_all() -> None:
    db_url = os.getenv("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL missing in .env")

    all_rows: list[tuple[str, str, str, str]] = []
    for city in CITIES:
        for url in (
            f"https://in.bookmyshow.com/explore/upcoming-movies-{city}",
            f"https://in.bookmyshow.com/explore/movies-{city}",
        ):
            status, final_url, html = await fetch_url_cffi(url, timeout=20)
            if status != 200:
                print(f"[SKIP] {status} -> {url}")
                continue
            rows = parse_bms_movies(html, final_url, city)
            print(f"[OK] {city} ({url}): {len(rows)} movies")
            all_rows.extend(rows)

    if not all_rows:
        print("No BMS movies fetched.")
        return

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO catalog_movies (city_slug, platform, title, url, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (city_slug, platform, title)
                DO UPDATE SET url = EXCLUDED.url, updated_at = NOW();
                """,
                all_rows,
            )
        conn.commit()
    print(f"Synced {len(all_rows)} rows to Neon DB.")


if __name__ == "__main__":
    asyncio.run(sync_all())