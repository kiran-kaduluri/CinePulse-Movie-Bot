import re
from playwright.async_api import Page
from app.scrapers.base import BaseScraper, ScrapeResult


class DistrictScraper(BaseScraper):
    async def check_tickets(
        self,
        page: Page,
        movie_url: str,
        target_date: str,
        target_theaters: list[str],
        showtime_slot: str = "ANY",
    ) -> ScrapeResult:
        try:
            from app.scrapers.factory import resolve_short_url
            movie_url = resolve_short_url(movie_url)
            formatted_date = f"{target_date[:4]}-{target_date[4:6]}-{target_date[6:8]}"
            clean_url = movie_url.split("?")[0].rstrip("/")
            target_url = f"{clean_url}?fromdate={formatted_date}"

            await page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(2000)

            # Reject if District redirected to homepage or non-movie page
            if "/movies/" not in page.url.lower() or "-movie-tickets" not in page.url.lower():
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=page.url)

            body_text = await page.inner_text("body")
            low_text = body_text.lower()

            closed_markers = [
                "no shows available",
                "coming soon",
                "tickets will be available soon",
                "no movies found",
            ]
            if any(m in low_text for m in closed_markers):
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=page.url)

            showtimes = self.filter_showtimes(body_text, showtime_slot)
            if not showtimes:
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=page.url)

            matched_theaters = [
                t for t in target_theaters if t.lower() in body_text.lower()
            ]
            if target_theaters and not matched_theaters:
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=page.url)

            return ScrapeResult(
                is_open=True,
                theaters=matched_theaters,
                showtimes=showtimes,
                booking_url=page.url,
                raw_text=body_text,
            )
        except Exception as exc:
            return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=movie_url, error=str(exc))