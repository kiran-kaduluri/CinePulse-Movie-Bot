import httpx
from app.scrapers.base import BaseScraper, ScrapeResult, html_to_text

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}


class DistrictScraper(BaseScraper):
    async def check_tickets(
        self,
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

            async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=20) as client:
                resp = await client.get(target_url)

            final_url = str(resp.url)
            if "/movies/" not in final_url.lower() or "-movie-tickets" not in final_url.lower():
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=final_url)

            body_text = html_to_text(resp.text)
            low_text = body_text.lower()

            closed_markers = [
                "no shows available",
                "coming soon",
                "tickets will be available soon",
                "no movies found",
            ]
            if any(m in low_text for m in closed_markers):
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=final_url)

            showtimes = self.filter_showtimes(body_text, showtime_slot)
            if not showtimes:
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=final_url)

            matched_theaters = [
                t for t in target_theaters if t.lower() in low_text
            ]
            if target_theaters and not matched_theaters:
                return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=final_url)

            return ScrapeResult(
                is_open=True,
                theaters=matched_theaters,
                showtimes=showtimes,
                booking_url=final_url,
                raw_text=body_text,
            )
        except Exception as exc:
            return ScrapeResult(is_open=False, theaters=[], showtimes=[], booking_url=movie_url, error=str(exc))
