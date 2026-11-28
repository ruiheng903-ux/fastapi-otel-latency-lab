"""SQLite database initialization and query helpers (sync N+1 vs async batched)."""

from __future__ import annotations

import os
import random
import sqlite3
from pathlib import Path
from typing import Any

import aiosqlite

DB_PATH = Path(os.getenv("LAB_DB_PATH", Path(__file__).resolve().parent.parent / "orders.db"))


def init_db(db_path: Path = DB_PATH, num_users: int = 200, orders_per_user: int = 20) -> Path:
    """Create and seed a deterministic SQLite database if it does not exist."""
    if db_path.exists():
        return db_path

    rng = random.Random(42)
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                tier TEXT NOT NULL
            );

            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount_cents INTEGER NOT NULL,
                status TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users (id)
            );

            CREATE INDEX idx_orders_user_id ON orders (user_id);
            """
        )

        tiers = ("free", "pro", "enterprise")
        users = [(i, f"user_{i:03d}", tiers[i % len(tiers)]) for i in range(1, num_users + 1)]
        cur.executemany("INSERT INTO users (id, name, tier) VALUES (?, ?, ?)", users)

        statuses = ("paid", "paid", "paid", "refunded")
        orders: list[tuple[int, int, str]] = []
        for user_id in range(1, num_users + 1):
            for _ in range(orders_per_user):
                orders.append((user_id, rng.randint(500, 25000), rng.choice(statuses)))

        cur.executemany(
            "INSERT INTO orders (user_id, amount_cents, status) VALUES (?, ?, ?)",
            orders,
        )
        conn.commit()
    finally:
        conn.close()

    return db_path


def fetch_users_sync(limit: int, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    """Blocking sqlite3 call fetching top N users."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, name, tier FROM users ORDER BY id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def fetch_user_order_stats_sync(user_id: int, db_path: Path = DB_PATH) -> dict[str, int]:
    """Blocking per-user query (creates an N+1 pattern when called in a loop)."""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT COUNT(*) AS order_count, COALESCE(SUM(amount_cents), 0) AS total_cents
            FROM orders
            WHERE user_id = ? AND status = 'paid'
            """,
            (user_id,),
        ).fetchone()
        return {"order_count": int(row[0]), "total_cents": int(row[1])}
    finally:
        conn.close()


async def fetch_user_summaries_batched(limit: int, db_path: Path = DB_PATH) -> list[dict[str, Any]]:
    """Single non-blocking aggregated query eliminating the N+1 problem."""
    async with aiosqlite.connect(db_path) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute(
            """
            SELECT
                u.id,
                u.name,
                u.tier,
                COUNT(o.id) AS order_count,
                COALESCE(SUM(o.amount_cents), 0) AS total_cents
            FROM users u
            LEFT JOIN orders o
                ON o.user_id = u.id AND o.status = 'paid'
            WHERE u.id IN (
                SELECT id FROM users ORDER BY id ASC LIMIT ?
            )
            GROUP BY u.id, u.name, u.tier
            ORDER BY u.id ASC
            """,
            (limit,),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "name": r["name"],
                    "tier": r["tier"],
                    "order_count": int(r["order_count"]),
                    "total_cents": int(r["total_cents"]),
                }
                for r in rows
            ]
