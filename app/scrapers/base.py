import asyncio
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from bs4 import BeautifulSoup
from curl_cffi import requests as cffi_requests


def html_to_text(html: str) -> str:
    """Convert raw HTML to clean newline-separated visible text."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines)


async def fetch_url_cffi(url: str, timeout: int = 20) -> tuple[int, str, str]:
    """Fetch a URL using curl_cffi Chrome impersonation in a worker thread.
    Returns (status_code, final_url, html_text).
    """
    def _do_get() -> tuple[int, str, str]:
        resp = cffi_requests.get(url, impersonate="chrome", timeout=timeout, allow_redirects=True)
        return resp.status_code, str(resp.url), resp.text

    return await asyncio.to_thread(_do_get)


@dataclass
class VariantResult:
    variant_key: str
    label: str
    theaters: list[str] = field(default_factory=list)
    showtimes: list[str] = field(default_factory=list)
    booking_url: str = ""
    raw_text: str = ""


@dataclass
class ScrapeResult:
    is_open: bool = False
    theaters: list[str] = field(default_factory=list)
    showtimes: list[str] = field(default_factory=list)
    booking_url: str = ""
    raw_text: str = ""
    variants: list[VariantResult] = field(default_factory=list)
    error: str | None = None


ShowResult = ScrapeResult
ShowtimeResult = ScrapeResult


class BaseScraper(ABC):
    @staticmethod
    def filter_showtimes(text: str, slot: str = "ANY") -> list[str]:
        times = sorted(
            set(m.upper() for m in re.findall(r"\b(?:0?\d|1[0-2]):[0-5]\d\s*(?:AM|PM)\b", text, re.I))
        )
        if not slot or slot.upper() == "ANY":
            return times

        filtered: list[str] = []
        slot_up = slot.upper()
        for t in times:
            m = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)", t, re.I)
            if not m:
                continue
            hour = int(m.group(1))
            mer = m.group(3).upper()
            if mer == "PM" and hour != 12:
                hour += 12
            elif mer == "AM" and hour == 12:
                hour = 0

            if slot_up == "MORNING" and 5 <= hour < 12:
                filtered.append(t)
            elif slot_up == "AFTERNOON" and 12 <= hour < 16:
                filtered.append(t)
            elif slot_up == "EVENING" and 16 <= hour < 20:
                filtered.append(t)
            elif slot_up == "NIGHT" and (hour >= 20 or hour < 5):
                filtered.append(t)
        return filtered

    @abstractmethod
    async def check_tickets(
        self,
        movie_url: str,
        target_date: str,
        target_theaters: list[str],
        showtime_slot: str = "ANY",
    ) -> ScrapeResult:
        pass
