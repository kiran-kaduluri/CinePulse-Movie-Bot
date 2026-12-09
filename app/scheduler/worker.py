import asyncio
import logging
import random
from datetime import datetime
import aiosqlite
from playwright.async_api import async_playwright
from playwright_stealth import Stealth
from telegram.ext import ContextTypes

from app.database.db import (
    get_unique_active_targets,
    get_matching_subscribers,
    is_variant_notified,
    mark_variant_notified,
)
from app.scrapers.base import BaseScraper, VariantResult
from app.scrapers.factory import get_scraper, extract_movie_name

logger = logging.getLogger(__name__)


async def _cleanup_expired_subscriptions() -> None:
    """Delete subscriptions whose target_date has already passed."""
    today_str = datetime.now().strftime("%Y%m%d")
    async with aiosqlite.connect("D:/cinepulse-bot/cinepulse.db") as db:
        cur = await db.execute(
            "DELETE FROM subscriptions WHERE target_date < ?", (today_str,)
        )
        if cur.rowcount and cur.rowcount > 0:
            await db.commit()
            logger.info("Auto-cleaned %d expired subscription(s) before %s.", cur.rowcount, today_str)


async def check_all_targets(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Periodic background job checking all deduplicated active targets across all languages/formats."""
    await _cleanup_expired_subscriptions()

    targets = await get_unique_active_targets()
    if not targets:
        return

    logger.info("Checking %d unique target(s)...", len(targets))

    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=True)
        browser_context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1366, "height": 768},
        )
        page = await browser_context.new_page()
        await BaseScraper.optimize_page(page)

        for target in targets:
            platform = target["platform"]
            movie_url = target["movie_url"]
            target_date = target["target_date"]

            subscribers = await get_matching_subscribers(movie_url, target_date)
            if not subscribers:
                continue

            scraper = get_scraper(platform)
            result = await scraper.check_tickets(
                page=page,
                movie_url=movie_url,
                target_date=target_date,
                target_theaters=[],
                showtime_slot="ANY",
            )

            if result.error:
                logger.warning("[%s] Error scraping %s: %s", platform, movie_url, result.error)
                continue

            if not result.is_open:
                logger.info("[%s] Not open yet: %s (%s)", platform, movie_url, target_date)
                await asyncio.sleep(random.uniform(2.0, 4.5))
                continue

            # Support both multi-variant scrapers (BMS) and single-variant scrapers (District)
            variants = result.variants or [
                VariantResult(
                    variant_key=f"DEFAULT:{target_date}",
                    label=extract_movie_name(movie_url),
                    theaters=result.theaters,
                    showtimes=result.showtimes,
                    booking_url=result.booking_url,
                    raw_text=result.raw_text,
                )
            ]

            for variant in variants:
                body_text = variant.raw_text or result.raw_text
                scraped_theaters = variant.theaters or ["All Listed Theaters"]

                for sub in subscribers:
                    req_theaters = [t.strip() for t in sub["theaters"].split(",") if t.strip()]

                    if req_theaters:
                        candidate_theaters = [
                            st for st in scraped_theaters
                            if any(rt.lower() in st.lower() for rt in req_theaters)
                        ]
                        if not candidate_theaters:
                            continue
                    else:
                        candidate_theaters = scraped_theaters

                    new_theaters: list[str] = []
                    for theater in candidate_theaters:
                        theater_key = f"{variant.variant_key}:{theater.strip().lower()}"
                        if not await is_variant_notified(sub["id"], theater_key):
                            new_theaters.append(theater)

                    if not new_theaters:
                        continue

                    matched_times = scraper.filter_showtimes(body_text, sub["showtime_slot"])
                    if not matched_times:
                        continue

                    theater_display = ", ".join(new_theaters)
                    times_display = ", ".join(matched_times[:6])

                    alert_msg = (
                        f"🎟️ *TICKETS ARE LIVE ON {platform}!* 🎟️\n\n"
                        f"🎬 *Movie:* {variant.label}\n"
                        f"📅 *Date:* `{target_date}`\n"
                        f"📍 *Theaters:* {theater_display}\n"
                        f"⏰ *Shows:* {times_display}\n\n"
                        f"🔗 [BOOK TICKETS NOW]({variant.booking_url})"
                    )

                    try:
                        await context.bot.send_message(
                            chat_id=sub["chat_id"],
                            text=alert_msg,
                            parse_mode="Markdown",
                        )
                        for theater in new_theaters:
                            theater_key = f"{variant.variant_key}:{theater.strip().lower()}"
                            await mark_variant_notified(sub["id"], theater_key)
                        logger.info(
                            "Alert sent to chat_id=%s (Sub #%s, Variant=%s, Theaters=%s)",
                            sub["chat_id"],
                            sub["id"],
                            variant.variant_key,
                            theater_display,
                        )
                    except Exception as send_err:
                        logger.error("Failed to send alert to %s: %s", sub["chat_id"], send_err)

            await asyncio.sleep(random.uniform(2.0, 4.5))

        await browser.close()