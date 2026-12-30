import logging
import re
from urllib.parse import urlparse
from app.scrapers.base import BaseScraper, ScrapeResult, VariantResult, fetch_url_cffi, html_to_text

logger = logging.getLogger(__name__)


def _parse_bms_url(movie_url: str) -> tuple[str, str, str] | None:
    """Extract (city, slug, et_code) from any BMS movie or buytickets URL."""
    clean_url = movie_url.split("?")[0].rstrip("/")
    path = urlparse(clean_url).path.strip("/")
    segments = [s for s in path.split("/") if s]

    if len(segments) >= 5 and segments[0] == "movies" and segments[3] == "buytickets":
        return segments[1].lower(), segments[2].lower(), segments[4].upper()

    if len(segments) >= 4 and segments[0] == "movies" and segments[3].upper().startswith("ET00"):
        return segments[1].lower(), segments[2].lower(), segments[3].upper()

    return None


def _matches_slot(showtime: str, slot: str) -> bool:
    if not slot or slot.upper() == "ANY":
        return True
    m = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)", showtime.strip(), re.I)
    if not m:
        return True
    hour = int(m.group(1))
    mer = m.group(3).upper()
    if mer == "PM" and hour != 12:
        hour += 12
    elif mer == "AM" and hour == 12:
        hour = 0

    slot_up = slot.upper()
    if slot_up == "MORNING":
        return 5 <= hour < 12
    if slot_up == "AFTERNOON":
        return 12 <= hour < 16
    if slot_up == "EVENING":
        return 16 <= hour < 20
    if slot_up == "NIGHT":
        return hour >= 20 or hour < 5
    return True


def _extract_variant_label(body_text: str, movie_url: str, et_code: str) -> str:
    parsed = _parse_bms_url(movie_url)
    if parsed:
        _, slug, _ = parsed
        clean_slug = re.sub(
            r"-(?:english|telugu|hindi|tamil|malayalam|kannada|3d|2d|imax|4dx)$",
            "",
            slug,
            flags=re.I,
        )
        title_line = " ".join(w.capitalize() for w in clean_slug.split("-"))
    else:
        title_line = et_code

    format_line = ""
    for ln in body_text.splitlines()[:35]:
        ln = ln.strip()
        if re.search(
            r"\b(Telugu|English|Hindi|Tamil|Malayalam|Kannada)\s*-\s*(2D|3D|IMAX|4DX|ICE|SCREENX)\b",
            ln,
            re.I,
        ):
            format_line = ln
            break

    if format_line and format_line.lower() not in title_line.lower():
        return f"{title_line} ({format_line})"
    return title_line


def _parse_theaters_and_times(
    body_text: str, target_theaters: list[str], showtime_slot: str
) -> tuple[list[str], list[str]]:
    lines = [ln.strip() for ln in body_text.splitlines() if ln.strip()]
    time_pattern = re.compile(r"\b(0?\d|1[0-2]):[0-5]\d\s*(?:AM|PM)\b", re.I)
    ignore_words = (
        "bookmyshow", "filters", "price range", "show timings",
        "available", "fast filling", "almost full", "sold out",
        "cancellation", "m-ticket", "food", "beverage", "subtitles",
    )
    current_theater = ""
    matched_theaters: list[str] = []
    matched_showtimes: list[str] = []

    for ln in lines:
        low = ln.lower()
        if (
            not time_pattern.search(ln)
            and 4 <= len(ln) <= 95
            and not any(w in low for w in ignore_words)
            and (":" in ln or "," in ln or any(
                k in low for k in [
                    "inox", "pvr", "cinepolis", "multiplex", "cinema",
                    "theatre", "theater", "mall", "lakshmi", "laxi",
                    "surya", "devi", "padmapriya", "tirumala", "anand",
                    "amb", "prasads", "ags", "sathyam",
                ]
            ))
        ):
            current_theater = ln

        for match in time_pattern.finditer(ln):
            show_time = match.group(0).upper()
            t_name = current_theater or "BMS Theater"

            if target_theaters and not any(t.lower() in t_name.lower() for t in target_theaters):
                continue
            if not _matches_slot(show_time, showtime_slot):
                continue

            if t_name not in matched_theaters:
                matched_theaters.append(t_name)
            if show_time not in matched_showtimes:
                matched_showtimes.append(show_time)

    return matched_theaters, matched_showtimes


class BMSScraper(BaseScraper):
    async def _discover_all_et_codes(self, movie_url: str, primary_et: str) -> list[str]:
        et_codes: list[str] = [primary_et]
        parsed = _parse_bms_url(movie_url)
        if not parsed:
            return et_codes

        city, slug, _ = parsed
        base_slug = re.sub(
            r"-(?:english|telugu|hindi|tamil|malayalam|kannada|3d|2d|imax|4dx)$",
            "",
            slug,
            flags=re.I,
        )
        if base_slug != slug:
            return et_codes

        info_url = f"https://in.bookmyshow.com/movies/{city}/{slug}/{primary_et}"
        try:
            status, _, html = await fetch_url_cffi(info_url, timeout=20)
            if status != 200:
                return et_codes
            for m in re.finditer(
                rf"(?:{re.escape(base_slug)}[^\"'\s<>]*/|/buytickets/|\"eventCode\"\s*:\s*\"|\"etCode\"\s*:\s*\")(ET00\d{{6}})",
                html,
                re.I,
            ):
                code = m.group(1).upper()
                if code not in et_codes:
                    et_codes.append(code)
        except Exception:
            pass

        return et_codes[:8]

    async def check_tickets(
        self,
        movie_url: str,
        target_date: str,
        target_theaters: list[str],
        showtime_slot: str = "ANY",
    ) -> ScrapeResult:
        parsed = _parse_bms_url(movie_url)
        if not parsed:
            return ScrapeResult(is_open=False, booking_url=movie_url)

        city, slug, primary_et = parsed
        et_codes = await self._discover_all_et_codes(movie_url, primary_et)

        open_variants: list[VariantResult] = []
        all_theaters: list[str] = []
        all_showtimes: list[str] = []
        combined_text_parts: list[str] = []
        last_url = movie_url

        for et_code in et_codes:
            direct_url = f"https://in.bookmyshow.com/movies/{city}/{slug}/buytickets/{et_code}/{target_date}"
            try:
                status, final_url, html = await fetch_url_cffi(direct_url, timeout=25)
            except Exception as exc:
                return ScrapeResult(is_open=False, booking_url=last_url, error=str(exc))

            last_url = final_url
            logger.info(
                "[BMS] status=%s len=%s final_url=%s",
                status,
                len(html) if html else 0,
                final_url,
            )
            if status != 200:
                return ScrapeResult(
                    is_open=False,
                    booking_url=last_url,
                    error=f"HTTP {status}",
                )
            if "/buytickets/" not in final_url or target_date not in final_url:
                continue

            body_text = html_to_text(html)
            theaters, showtimes = _parse_theaters_and_times(body_text, target_theaters, showtime_slot)
            if not showtimes:
                continue

            label = _extract_variant_label(body_text, movie_url, et_code)
            open_variants.append(
                VariantResult(
                    variant_key=f"{et_code}:{target_date}",
                    label=label,
                    theaters=theaters,
                    showtimes=showtimes,
                    booking_url=final_url,
                    raw_text=body_text,
                )
            )
            combined_text_parts.append(body_text)
            for t in theaters:
                if t not in all_theaters:
                    all_theaters.append(t)
            for s in showtimes:
                if s not in all_showtimes:
                    all_showtimes.append(s)

        return ScrapeResult(
            is_open=bool(open_variants),
            theaters=all_theaters,
            showtimes=all_showtimes,
            booking_url=open_variants[0].booking_url if open_variants else last_url,
            raw_text="\n".join(combined_text_parts),
            variants=open_variants,
        )