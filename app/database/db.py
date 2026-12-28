from datetime import datetime
import aiosqlite
from app.config import DB_PATH, DATABASE_URL

USE_PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
_pg_pool = None


async def _get_pg_pool():
    global _pg_pool
    if _pg_pool is None:
        import asyncpg
        dsn = DATABASE_URL.replace("postgres://", "postgresql://", 1)
        _pg_pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5)
    return _pg_pool


async def init_db() -> None:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id SERIAL PRIMARY KEY,
                    chat_id BIGINT NOT NULL,
                    username TEXT,
                    platform TEXT NOT NULL,
                    movie_url TEXT NOT NULL,
                    target_date TEXT NOT NULL,
                    theaters TEXT DEFAULT '',
                    showtime_slot TEXT DEFAULT 'ANY',
                    status TEXT DEFAULT 'ACTIVE',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notified_variants (
                    sub_id INTEGER NOT NULL,
                    variant_key TEXT NOT NULL,
                    notified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (sub_id, variant_key)
                )
                """
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                username TEXT,
                platform TEXT NOT NULL,
                movie_url TEXT NOT NULL,
                target_date TEXT NOT NULL,
                theaters TEXT DEFAULT '',
                showtime_slot TEXT DEFAULT 'ANY',
                status TEXT DEFAULT 'ACTIVE',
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
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            return await conn.fetchval(
                """
                INSERT INTO subscriptions (chat_id, username, platform, movie_url, target_date, theaters, showtime_slot)
                VALUES ($1, $2, $3, $4, $5, $6, $7)
                RETURNING id
                """,
                chat_id, username, platform, movie_url, target_date, theaters, showtime_slot,
            )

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
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM subscriptions WHERE chat_id = $1 AND status = 'ACTIVE' ORDER BY id DESC",
                chat_id,
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM subscriptions WHERE chat_id = ? AND status = 'ACTIVE' ORDER BY id DESC",
            (chat_id,),
        )
        return [dict(row) for row in await cursor.fetchall()]


async def cancel_subscription(sub_id: int, chat_id: int) -> bool:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM notified_variants WHERE sub_id = $1", sub_id)
            res = await conn.execute(
                "DELETE FROM subscriptions WHERE id = $1 AND chat_id = $2",
                sub_id, chat_id,
            )
            return res.endswith("1")

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM notified_variants WHERE sub_id = ?", (sub_id,))
        cursor = await db.execute(
            "DELETE FROM subscriptions WHERE id = ? AND chat_id = ?",
            (sub_id, chat_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_unique_active_targets() -> list[dict]:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT DISTINCT platform, movie_url, target_date FROM subscriptions WHERE status = 'ACTIVE'"
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT DISTINCT platform, movie_url, target_date FROM subscriptions WHERE status = 'ACTIVE'"
        )
        return [dict(row) for row in await cursor.fetchall()]


async def get_matching_subscribers(movie_url: str, target_date: str) -> list[dict]:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM subscriptions WHERE movie_url = $1 AND target_date = $2 AND status = 'ACTIVE'",
                movie_url, target_date,
            )
            return [dict(r) for r in rows]

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM subscriptions WHERE movie_url = ? AND target_date = ? AND status = 'ACTIVE'",
            (movie_url, target_date),
        )
        return [dict(row) for row in await cursor.fetchall()]


async def is_variant_notified(sub_id: int, variant_key: str) -> bool:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchval(
                "SELECT 1 FROM notified_variants WHERE sub_id = $1 AND variant_key = $2",
                sub_id, variant_key,
            )
            return row is not None

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM notified_variants WHERE sub_id = ? AND variant_key = ?",
            (sub_id, variant_key),
        )
        return (await cursor.fetchone()) is not None


async def mark_variant_notified(sub_id: int, variant_key: str) -> None:
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO notified_variants (sub_id, variant_key) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                sub_id, variant_key,
            )
        return

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO notified_variants (sub_id, variant_key) VALUES (?, ?)",
            (sub_id, variant_key),
        )
        await db.commit()


async def mark_as_notified(sub_ids: list[int]) -> None:
    if not sub_ids:
        return
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE subscriptions SET status = 'NOTIFIED' WHERE id = ANY($1::int[])",
                sub_ids,
            )
        return

    placeholders = ",".join("?" for _ in sub_ids)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE subscriptions SET status = 'NOTIFIED' WHERE id IN ({placeholders})",
            sub_ids,
        )
        await db.commit()


async def cleanup_expired_subscriptions() -> int:
    today_str = datetime.now().strftime("%Y%m%d")
    if USE_PG:
        pool = await _get_pg_pool()
        async with pool.acquire() as conn:
            res = await conn.execute("DELETE FROM subscriptions WHERE target_date < $1", today_str)
            return int(res.split()[-1])

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM subscriptions WHERE target_date < ?", (today_str,))
        await db.commit()
        return cur.rowcount or 0
