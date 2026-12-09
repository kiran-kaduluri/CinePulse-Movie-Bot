import re
from dataclasses import dataclass, field
from abc import ABC, abstractmethod
from playwright.async_api import Page, Route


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
    async def optimize_page(page: Page) -> None:
        async def _handle_route(route: Route) -> None:
            try:
                if route.request.resource_type in ("image", "media", "font"):
                    await route.abort()
                else:
                    await route.continue_()
            except Exception:
                pass

        await page.route("**/*", _handle_route)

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
        page: Page,
        movie_url: str,
        target_date: str,
        target_theaters: list[str],
        showtime_slot: str = "ANY",
    ) -> ScrapeResult:
        pass