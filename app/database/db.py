import aiosqlite
from app.config import DB_PATH


async def init_db() -> None:
    """Create the subscriptions and notified_variants tables if they don't exist."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                username TEXT,
                platform TEXT NOT NULL,          -- 'BMS' or 'DISTRICT'
                movie_url TEXT NOT NULL,
                target_date TEXT NOT NULL,       -- YYYYMMDD format
                theaters TEXT DEFAULT '',        -- Comma-separated e.g. 'INOX,Surya' or '' for any
                showtime_slot TEXT DEFAULT 'ANY',-- MORNING, AFTERNOON, EVENING, NIGHT, ANY
                status TEXT DEFAULT 'ACTIVE',    -- 'ACTIVE' or 'NOTIFIED'
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS notified_variants (
                sub_id INTEGER NOT NULL,
                variant_key TEXT NOT NULL,
                notified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (sub_id, variant_key)
            )
            """
        )
        await db.commit()


async def add_subscription(
    chat_id: int,
    username: str,
    platform: str,
    movie_url: str,
    target_date: str,
    theaters: str = "",
    showtime_slot: str = "ANY",
) -> int:
    """Insert a new user alert subscription and return its ID."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """
            INSERT INTO subscriptions (chat_id, username, platform, movie_url, target_date, theaters, showtime_slot)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (chat_id, username, platform, movie_url, target_date, theaters, showtime_slot),
        )
        await db.commit()
        return cursor.lastrowid


async def get_user_subscriptions(chat_id: int) -> list[dict]:
    """Fetch all ACTIVE alerts for a specific user."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM subscriptions WHERE chat_id = ? AND status = 'ACTIVE' ORDER BY id DESC",
            (chat_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def cancel_subscription(sub_id: int, chat_id: int) -> bool:
    """Delete an active subscription owned by the user."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM notified_variants WHERE sub_id = ?", (sub_id,))
        cursor = await db.execute(
            "DELETE FROM subscriptions WHERE id = ? AND chat_id = ?",
            (sub_id, chat_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_unique_active_targets() -> list[dict]:
    """Return deduplicated (platform, movie_url, target_date) combinations for the scraper."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT DISTINCT platform, movie_url, target_date
            FROM subscriptions
            WHERE status = 'ACTIVE'
            """
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_matching_subscribers(movie_url: str, target_date: str) -> list[dict]:
    """Fetch all ACTIVE user subscriptions waiting on this movie and date."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT * FROM subscriptions
            WHERE movie_url = ? AND target_date = ? AND status = 'ACTIVE'
            """,
            (movie_url, target_date),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def is_variant_notified(sub_id: int, variant_key: str) -> bool:
    """Check if this specific language/format variant was already alerted for sub_id."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM notified_variants WHERE sub_id = ? AND variant_key = ?",
            (sub_id, variant_key),
        )
        return (await cursor.fetchone()) is not None


async def mark_variant_notified(sub_id: int, variant_key: str) -> None:
    """Record that this language/format variant was alerted for sub_id."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO notified_variants (sub_id, variant_key) VALUES (?, ?)",
            (sub_id, variant_key),
        )
        await db.commit()


async def mark_as_notified(sub_ids: list[int]) -> None:
    """Mark alerted subscriptions as NOTIFIED."""
    if not sub_ids:
        return
    placeholders = ",".join("?" for _ in sub_ids)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE subscriptions SET status = 'NOTIFIED' WHERE id IN ({placeholders})",
            sub_ids,
        )
        await db.commit()