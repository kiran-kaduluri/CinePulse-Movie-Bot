import hashlib
import re
from datetime import datetime, timedelta
import aiosqlite
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputTextMessageContent,
)
from telegram.ext import ContextTypes, ConversationHandler
from app.database.db import add_subscription, get_user_subscriptions, cancel_subscription
from app.scrapers.factory import (
    detect_platform,
    extract_movie_name,
    fetch_movie_release_date,
    resolve_short_url,
)
from app.scrapers.catalog import (
    SUPPORTED_CITIES,
    fetch_city_movies,
    search_live_movie,
    search_cached_movies,
    _CATALOG_CACHE,
)

SELECT_DATE, TYPING_DATE, SELECT_THEATER, TYPING_THEATER, SELECT_SLOT, TYPING_MOVIE_SEARCH = range(6)

CITY_THEATERS = {
    "kakinada": ["INOX", "Devi", "Surya"],
    "chennai": ["PVR", "Sathyam", "AGS", "Luxe"],
    "hyderabad": ["PVR", "AMB", "Prasads", "INOX"],
    "visakhapatnam": ["INOX", "PVR", "Jagadamba"],
    "vijayawada": ["PVR", "INOX", "Capital"],
    "bengaluru": ["PVR", "INOX", "Cinepolis"],
}

# Theaters that release tickets exclusively on District
DISTRICT_ONLY_THEATERS = {"devi", "devi multiplex"}


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = (
        "🎬 *Welcome to CinePulse Alert Bot!* 🎟️\n\n"
        "*3 Ways to Set an Alert on Mobile:*\n"
        "1️⃣ Tap `/upcoming` to browse or search movies by city\n"
        "2️⃣ Type `@CinePulse_Movie_Bot <movie>` in chat for instant search\n"
        "3️⃣ Paste or share any *BookMyShow* / *District* movie link directly\n\n"
        "*Other Commands:*\n"
        "• `/mylist` — View active alerts\n"
        "• `/cancel <id>` — Stop an alert\n"
        "• `/stats` — Live bot & alert counts"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")


# --- 1. /upcoming CITY BROWSER & LIVE MOVIE SEARCH ---

async def upcoming_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    buttons = [
        InlineKeyboardButton(label, callback_data=f"CITY:{slug}")
        for slug, label in SUPPORTED_CITIES.items()
    ]
    keyboard = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    await update.message.reply_text(
        "🏙️ *Select a City* to browse upcoming & running movies:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )


async def city_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    parts = query.data.split(":")
    city_slug = parts[1]
    force = len(parts) > 2 and parts[2] == "REFRESH"
    city_name = SUPPORTED_CITIES.get(city_slug, city_slug.title())

    context.user_data["selected_city"] = city_slug
    await query.edit_message_text(f"🔍 Scanning *{city_name}* on BMS & District...", parse_mode="Markdown")
    movies = await fetch_city_movies(city_slug, force_refresh=force)

    context.user_data["catalog_movies"] = movies[:25]
    keyboard = [
        [InlineKeyboardButton(f"🎬 {m.title} ({m.platform})", callback_data=f"PICKMOV:{idx}")]
        for idx, m in enumerate(movies[:25])
    ]
    keyboard.append([
        InlineKeyboardButton("🔎 Type Movie Name", callback_data=f"SEARCHMOV:{city_slug}"),
        InlineKeyboardButton("🔄 Refresh List", callback_data=f"CITY:{city_slug}:REFRESH"),
    ])

    header = (
        f"🎥 *Movies in {city_name}* ({len(movies[:25])} found) — Tap one or search:"
        if movies
        else f"⚠️ No movies auto-loaded for *{city_name}*. Tap **Type Movie Name** below:"
    )
    await query.edit_message_text(
        header,
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )


async def prompt_movie_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    city_slug = query.data.split(":", 1)[1]
    context.user_data["selected_city"] = city_slug
    city_name = SUPPORTED_CITIES.get(city_slug, city_slug.title())

    await query.edit_message_text(
        f"🔎 Type the *movie name* you want in *{city_name}* (e.g., `Dune`, `OG`, `Spirit`):",
        parse_mode="Markdown",
    )
    return TYPING_MOVIE_SEARCH


async def movie_search_typed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    movie_query = update.message.text.strip()
    city_slug = context.user_data.get("selected_city", "kakinada")
    city_name = SUPPORTED_CITIES.get(city_slug, city_slug.title())

    wait_msg = await update.message.reply_text(
        f"🔎 Searching *{movie_query}* in *{city_name}*...", parse_mode="Markdown"
    )
    matches = await search_live_movie(city_slug, movie_query)

    if not matches:
        await wait_msg.edit_text(
            f"❌ Couldn't find *{movie_query}* on BMS/District yet.\n"
            f"If it just got listed, paste its direct link here!",
            parse_mode="Markdown",
        )
        return ConversationHandler.END

    context.user_data["catalog_movies"] = matches[:10]
    keyboard = [
        [InlineKeyboardButton(f"🎬 {m.title} ({m.platform})", callback_data=f"PICKMOV:{idx}")]
        for idx, m in enumerate(matches[:10])
    ]
    await wait_msg.edit_text(
        f"🎯 *Results for '{movie_query}' in {city_name}:*",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def catalog_movie_picked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    idx = int(query.data.split(":", 1)[1])
    movies = context.user_data.get("catalog_movies", [])

    if idx >= len(movies):
        await query.edit_message_text("⚠️ Session expired. Run `/upcoming` again.", parse_mode="Markdown")
        return ConversationHandler.END

    chosen = movies[idx]
    context.user_data["movie_url"] = chosen.url
    context.user_data["platform"] = chosen.platform
    context.user_data["movie_name"] = chosen.title

    await query.edit_message_text(f"⏳ Checking release date for *{chosen.title}*...", parse_mode="Markdown")
    return await _send_date_prompt(query, chosen.title, chosen.platform, edit=True, movie_url=chosen.url)


# --- 2. TELEGRAM INLINE SEARCH (@CinePulse_Movie_Bot <query>) ---

async def inline_movie_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query_text = update.inline_query.query.strip()

    if not _CATALOG_CACHE:
        await fetch_city_movies("kakinada")

    matches = search_cached_movies(query_text)
    results: list[InlineQueryResultArticle] = []

    for m in matches:
        result_id = hashlib.md5(f"{m.platform}:{m.url}".encode()).hexdigest()
        results.append(
            InlineQueryResultArticle(
                id=result_id,
                title=f"{m.title} ({m.platform})",
                description=f"📍 {m.city} • Tap to set instant ticket alert",
                input_message_content=InputTextMessageContent(message_text=m.url),
            )
        )

    await update.inline_query.answer(results, cache_time=60, is_personal=False)


# --- 3. DIRECT LINK HANDLER & 3-TAP SETUP FLOW ---

async def _send_date_prompt(
    target, movie_name: str, platform: str, edit: bool, movie_url: str = ""
) -> int:
    today = datetime.now()
    rel_yyyymmdd = await fetch_movie_release_date(movie_url) if movie_url else None

    if rel_yyyymmdd and rel_yyyymmdd > today.strftime("%Y%m%d"):
        rel_dt = datetime.strptime(rel_yyyymmdd, "%Y%m%d")
        d_next = (rel_dt + timedelta(days=1)).strftime("%Y%m%d")
        keyboard = [
            [
                InlineKeyboardButton(
                    f"🎬 Release Day ({rel_dt.strftime('%d %b')})",
                    callback_data=f"DATE:{rel_yyyymmdd}",
                ),
                InlineKeyboardButton(
                    f"Day 2 ({(rel_dt + timedelta(days=1)).strftime('%d %b')})",
                    callback_data=f"DATE:{d_next}",
                ),
            ],
            [InlineKeyboardButton("📅 Custom Date", callback_data="DATE:CUSTOM")],
        ]
    else:
        d0 = today.strftime("%Y%m%d")
        d1 = (today + timedelta(days=1)).strftime("%Y%m%d")
        keyboard = [
            [
                InlineKeyboardButton(f"Today ({today.strftime('%d %b')})", callback_data=f"DATE:{d0}"),
                InlineKeyboardButton(
                    f"Tomorrow ({(today + timedelta(days=1)).strftime('%d %b')})",
                    callback_data=f"DATE:{d1}",
                ),
            ],
            [InlineKeyboardButton("📅 Custom Date", callback_data="DATE:CUSTOM")],
        ]

    text = f"🎬 *{movie_name}* (`{platform}`)\n\nStep 1/3 — Select target date:"
    if edit:
        await target.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    else:
        await target.edit_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    return SELECT_DATE


async def handle_movie_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = update.message.text.strip()
    url_match = re.search(r"https?://\S+", text)
    if not url_match:
        return ConversationHandler.END

    movie_url = resolve_short_url(url_match.group(0))
    try:
        platform = detect_platform(movie_url)
    except ValueError as err:
        await update.message.reply_text(f"❌ {err}")
        return ConversationHandler.END

    movie_name = extract_movie_name(movie_url)
    context.user_data["movie_url"] = movie_url
    context.user_data["platform"] = platform
    context.user_data["movie_name"] = movie_name
    context.user_data.pop("selected_city", None)

    status_msg = await update.message.reply_text(
        f"⏳ Checking release date for *{movie_name}*...", parse_mode="Markdown"
    )
    return await _send_date_prompt(status_msg, movie_name, platform, edit=False, movie_url=movie_url)


async def date_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    choice = query.data.split(":", 1)[1]

    if choice == "CUSTOM":
        await query.edit_message_text("📅 Enter target date in `YYYYMMDD` format (e.g., `20261218`):", parse_mode="Markdown")
        return TYPING_DATE

    context.user_data["target_date"] = choice
    return await _ask_theater(query, context, edit=True)


async def custom_date_typed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    date_str = update.message.text.strip()
    if not re.fullmatch(r"\d{8}", date_str):
        await update.message.reply_text("❌ Invalid format. Please type 8 digits like `20261218`:", parse_mode="Markdown")
        return TYPING_DATE

    today_str = datetime.now().strftime("%Y%m%d")
    if date_str < today_str:
        await update.message.reply_text(
            f"❌ `{date_str}` has already passed! Please enter today (`{today_str}`) or a future date:",
            parse_mode="Markdown",
        )
        return TYPING_DATE

    context.user_data["target_date"] = date_str
    return await _ask_theater(update, context, edit=False)


async def _ask_theater(target, context: ContextTypes.DEFAULT_TYPE, edit: bool) -> int:
    city_slug = context.user_data.get("selected_city", "")
    if not city_slug:
        url_lower = context.user_data.get("movie_url", "").lower()
        for c in CITY_THEATERS:
            if f"/{c}/" in url_lower or f"-{c}" in url_lower:
                city_slug = c
                break

    popular = CITY_THEATERS.get(city_slug, ["PVR", "INOX"])
    theater_buttons = [
        InlineKeyboardButton(t, callback_data=f"THEATER:{t}") for t in popular[:3]
    ]

    keyboard = [
        [InlineKeyboardButton("All Theaters", callback_data="THEATER:ALL"), *theater_buttons[:2]],
        [
            *( [theater_buttons[2]] if len(theater_buttons) > 2 else [] ),
            InlineKeyboardButton("✏️ Type Theater Name", callback_data="THEATER:CUSTOM"),
        ],
    ]
    text = (
        f"🎬 *{context.user_data['movie_name']}* | 📅 `{context.user_data['target_date']}`\n\n"
        f"Step 2/3 — Choose preferred theater:"
    )
    if edit:
        await target.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    else:
        await target.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    return SELECT_THEATER


async def theater_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    choice = query.data.split(":", 1)[1]

    if choice == "CUSTOM":
        await query.edit_message_text("📍 Type theater name(s) separated by comma (e.g., `Devi, INOX`):", parse_mode="Markdown")
        return TYPING_THEATER

    context.user_data["theaters"] = "" if choice == "ALL" else choice
    return await _ask_slot(query, context, edit=True)


async def custom_theater_typed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["theaters"] = update.message.text.strip()
    return await _ask_slot(update, context, edit=False)


async def _ask_slot(target, context: ContextTypes.DEFAULT_TYPE, edit: bool) -> int:
    now = datetime.now()
    is_today = context.user_data.get("target_date") == now.strftime("%Y%m%d")
    hour = now.hour

    # Hide slots whose window has already passed today
    available_slots = []
    if not is_today or hour < 12:
        available_slots.append(InlineKeyboardButton("🌅 Morning", callback_data="SLOT:MORNING"))
    if not is_today or hour < 16:
        available_slots.append(InlineKeyboardButton("☀️ Afternoon", callback_data="SLOT:AFTERNOON"))
    if not is_today or hour < 20:
        available_slots.append(InlineKeyboardButton("🌆 Evening", callback_data="SLOT:EVENING"))
    if not is_today or hour < 23:
        available_slots.append(InlineKeyboardButton("🌙 Night", callback_data="SLOT:NIGHT"))

    if not available_slots:
        msg = "⏰ All showtime slots for *Today* have already passed! Please run `/upcoming` and pick *Tomorrow* or a future date."
        if edit:
            await target.edit_message_text(msg, parse_mode="Markdown")
        else:
            await target.message.reply_text(msg, parse_mode="Markdown")
        return ConversationHandler.END

    keyboard = [available_slots[i : i + 2] for i in range(0, len(available_slots), 2)]
    keyboard.append([InlineKeyboardButton("⚡ Any Showtime", callback_data="SLOT:ANY")])

    t_label = context.user_data["theaters"] or "All Theaters"
    text = (
        f"🎬 *{context.user_data['movie_name']}* | 📅 `{context.user_data['target_date']}` | 📍 {t_label}\n\n"
        f"Step 3/3 — Select showtime preference:"
    )
    if edit:
        await target.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    else:
        await target.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")
    return SELECT_SLOT


async def _resolve_district_url_if_needed(context: ContextTypes.DEFAULT_TYPE) -> tuple[str, str, str]:
    """Auto-route District-exclusive theaters (e.g. Devi) to District when user picked BMS."""
    platform = context.user_data["platform"]
    movie_url = context.user_data["movie_url"]
    movie_name = context.user_data["movie_name"]
    theaters_raw = context.user_data.get("theaters", "")

    chosen_list = [t.strip().lower() for t in theaters_raw.split(",") if t.strip()]
    if platform == "BMS" and chosen_list and all(t in DISTRICT_ONLY_THEATERS for t in chosen_list):
        city_slug = context.user_data.get("selected_city", "kakinada")
        matches = await search_live_movie(city_slug, movie_name)
        dist_hit = next((m for m in matches if m.platform == "DISTRICT"), None)
        if dist_hit:
            return "DISTRICT", dist_hit.url, "\nℹ️ _Auto-switched to District (Devi releases exclusively on District)._"
        return platform, movie_url, "\n⚠️ _Note: Devi usually releases on District—paste the District movie link if not found on BMS._"

    return platform, movie_url, ""


async def slot_chosen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    slot = query.data.split(":", 1)[1]

    await query.edit_message_text("⏳ Activating alert...", parse_mode="Markdown")
    platform, movie_url, auto_note = await _resolve_district_url_if_needed(context)

    data = context.user_data
    user = update.effective_user
    username = user.username or user.first_name or "User"

    sub_id = await add_subscription(
        chat_id=update.effective_chat.id,
        username=username,
        platform=platform,
        movie_url=movie_url,
        target_date=data["target_date"],
        theaters=data["theaters"],
        showtime_slot=slot,
    )

    theater_label = data["theaters"] if data["theaters"] else "All Theaters"
    await query.edit_message_text(
        f"✅ *Alert #{sub_id} Activated!*\n\n"
        f"🎬 *Movie:* {data['movie_name']}\n"
        f"🏷️ *Platform:* {platform}\n"
        f"📅 *Date:* `{data['target_date']}`\n"
        f"📍 *Theaters:* {theater_label}\n"
        f"⏰ *Slot:* {slot}{auto_note}\n\n"
        f"I'll ping you the second tickets open!",
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def mylist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    subs = await get_user_subscriptions(update.effective_chat.id)
    if not subs:
        await update.message.reply_text("📭 No active alerts. Tap `/upcoming` or paste any BMS/District link!", parse_mode="Markdown")
        return

    lines = ["📋 *Your Active Alerts:*\n"]
    for s in subs:
        m_name = extract_movie_name(s["movie_url"])
        t_label = s["theaters"] if s["theaters"] else "All"
        lines.append(
            f"• *#{s['id']} — {m_name}* (`{s['platform']}`)\n"
            f"  📅 `{s['target_date']}` | 📍 {t_label} | ⏰ {s['showtime_slot']}"
        )
    lines.append("\nUse `/cancel <id>` to remove an alert.")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def cancel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("⚠️ *Usage:* `/cancel <alert_id>` (check IDs with `/mylist`)", parse_mode="Markdown")
        return

    sub_id = int(context.args[0])
    removed = await cancel_subscription(sub_id, update.effective_chat.id)
    if removed:
        await update.message.reply_text(f"🗑️ Alert *#{sub_id}* cancelled.", parse_mode="Markdown")
    else:
        await update.message.reply_text(f"❌ Could not find active alert *#{sub_id}*.", parse_mode="Markdown")


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id

    async with aiosqlite.connect("D:/cinepulse-bot/cinepulse.db") as db:
        async with db.execute("SELECT COUNT(*) FROM subscriptions WHERE status = 'ACTIVE'") as cur:
            total_active = (await cur.fetchone())[0]

        async with db.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE chat_id = ? AND status = 'ACTIVE'", (chat_id,)
        ) as cur:
            user_active = (await cur.fetchone())[0]

        async with db.execute(
            "SELECT platform, COUNT(*) FROM subscriptions WHERE status = 'ACTIVE' GROUP BY platform"
        ) as cur:
            platform_rows = await cur.fetchall()

        async with db.execute("SELECT COUNT(*) FROM notified_variants") as cur:
            total_notified = (await cur.fetchone())[0]

        async with db.execute(
            """
            SELECT s.movie_url, s.target_date, s.platform
            FROM notified_variants n
            JOIN subscriptions s ON n.sub_id = s.id
            ORDER BY n.notified_at DESC LIMIT 3
            """
        ) as cur:
            recent_notified = await cur.fetchall()

    platform_breakdown = (
        ", ".join(f"{plat}: `{cnt}`" for plat, cnt in platform_rows)
        if platform_rows
        else "None"
    )

    recent_lines = []
    for url, t_date, plat in recent_notified:
        m_name = extract_movie_name(url)
        recent_lines.append(f"• {m_name} (`{plat}` | `{t_date}`)")

    recent_block = (
        "\n\n*Recent Pings:*\n" + "\n".join(recent_lines)
        if recent_lines
        else ""
    )

    msg = (
        "📊 *CinePulse Live Stats*\n\n"
        f"🔔 *Your Active Alerts:* `{user_active}`\n"
        f"🌐 *Total Active Alerts:* `{total_active}` ({platform_breakdown})\n"
        f"📨 *Notified Variants Sent:* `{total_notified}`"
        f"{recent_block}"
    )
    await update.message.reply_text(msg, parse_mode="Markdown")