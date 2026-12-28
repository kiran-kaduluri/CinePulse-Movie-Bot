import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from telegram import BotCommand
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    InlineQueryHandler,
    ConversationHandler,
    filters,
)

from app.config import BOT_TOKEN, CHECK_INTERVAL_SECONDS, PORT
from app.database.db import init_db
from app.scrapers.catalog import fetch_city_movies
from app.bot.handlers import (
    SELECT_DATE,
    TYPING_DATE,
    SELECT_THEATER,
    TYPING_THEATER,
    SELECT_SLOT,
    TYPING_MOVIE_SEARCH,
    start_cmd,
    upcoming_cmd,
    city_selected,
    prompt_movie_search,
    movie_search_typed,
    catalog_movie_picked,
    inline_movie_search,
    handle_movie_link,
    date_chosen,
    custom_date_typed,
    theater_chosen,
    custom_theater_typed,
    slot_chosen,
    mylist_cmd,
    cancel_cmd,
    stats_cmd,
)
from app.scheduler.worker import check_all_targets

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
    handlers=[logging.StreamHandler()],
)
logging.getLogger("httpx").setLevel(logging.WARNING)


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"CinePulse is running")

    def log_message(self, format: str, *args) -> None:
        pass  # Keep Render logs clean


def start_health_server() -> None:
    port = int(os.getenv("PORT", str(PORT)))
    server = HTTPServer(("0.0.0.0", port), _HealthHandler)
    logging.info("Health-check server listening on port %d", port)
    server.serve_forever()


async def post_init(application: Application) -> None:
    await init_db()
    await application.bot.set_my_commands([
        BotCommand("upcoming", "Browse or search movies by city"),
        BotCommand("mylist", "View your active ticket alerts"),
        BotCommand("cancel", "Stop an active alert (/cancel <id>)"),
        BotCommand("stats", "View live bot & alert stats"),
        BotCommand("start", "Show welcome guide"),
    ])
    logging.info("Pre-warming movie catalog cache for Kakinada & Hyderabad...")
    await fetch_city_movies("kakinada")
    await fetch_city_movies("hyderabad")
    logging.info("Database & Movie Catalog ready!")


def main() -> None:
    threading.Thread(target=start_health_server, daemon=True).start()

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    conv_handler = ConversationHandler(
        entry_points=[
            MessageHandler(
                filters.Regex(r"https?://(in\.bookmyshow\.com|(www\.|link\.)?district\.in)"),
                handle_movie_link,
            ),
            CallbackQueryHandler(catalog_movie_picked, pattern=r"^PICKMOV:"),
            CallbackQueryHandler(prompt_movie_search, pattern=r"^SEARCHMOV:"),
        ],
        states={
            SELECT_DATE: [CallbackQueryHandler(date_chosen, pattern=r"^DATE:")],
            TYPING_DATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, custom_date_typed)],
            SELECT_THEATER: [
                CallbackQueryHandler(theater_chosen, pattern=r"^THEATER:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, custom_theater_typed),
            ],
            TYPING_THEATER: [MessageHandler(filters.TEXT & ~filters.COMMAND, custom_theater_typed)],
            SELECT_SLOT: [CallbackQueryHandler(slot_chosen, pattern=r"^SLOT:")],
            TYPING_MOVIE_SEARCH: [MessageHandler(filters.TEXT & ~filters.COMMAND, movie_search_typed)],
        },
        fallbacks=[CommandHandler("cancel", cancel_cmd)],
    )

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("upcoming", upcoming_cmd))
    app.add_handler(CallbackQueryHandler(city_selected, pattern=r"^CITY:"))
    app.add_handler(InlineQueryHandler(inline_movie_search))
    app.add_handler(conv_handler)
    app.add_handler(CommandHandler("mylist", mylist_cmd))
    app.add_handler(CommandHandler("cancel", cancel_cmd))
    app.add_handler(CommandHandler("stats", stats_cmd))

    app.job_queue.run_repeating(
        check_all_targets,
        interval=CHECK_INTERVAL_SECONDS,
        first=10,
    )

    logging.info("Starting CinePulse polling loop...")
    app.run_polling()


if __name__ == "__main__":
    main()
