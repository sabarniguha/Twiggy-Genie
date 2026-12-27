"""SQLite access. One short-lived connection per unit of work; writes use BEGIN IMMEDIATE."""
import json
import sqlite3
from contextlib import contextmanager

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants(
  id TEXT PRIMARY KEY, name TEXT, city TEXT, cuisine TEXT, description TEXT,
  lat REAL, lng REAL, rating REAL, open_hours TEXT, is_open INTEGER, price_band INTEGER);
CREATE TABLE IF NOT EXISTS dishes(
  id TEXT PRIMARY KEY, restaurant_id TEXT REFERENCES restaurants(id), name TEXT, veg_type TEXT,
  jain_friendly INTEGER, spice_level INTEGER, allergens TEXT, price INTEGER,
  prep_minutes INTEGER, rating REAL);
CREATE INDEX IF NOT EXISTS ix_dish_rest ON dishes(restaurant_id);
CREATE INDEX IF NOT EXISTS ix_rest_city ON restaurants(city);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, email TEXT UNIQUE, password_hash TEXT,
  address TEXT, city TEXT, lat REAL, lng REAL, diet TEXT, allergens TEXT, budget INTEGER,
  cart_version INTEGER NOT NULL DEFAULT 0, created_at REAL, token_version INTEGER NOT NULL DEFAULT 0,
  require_approval INTEGER NOT NULL DEFAULT 0, recovery_hash TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS cart_items(
  user_id INTEGER REFERENCES users(id), dish_id TEXT REFERENCES dishes(id),
  quantity INTEGER CHECK(quantity > 0), added_at REAL, PRIMARY KEY(user_id, dish_id));
CREATE TABLE IF NOT EXISTS confirmations(
  id TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), cart_hash TEXT, total INTEGER,
  expires_at REAL, used_at REAL, created_at REAL, approved_at REAL);
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), restaurant_id TEXT, total INTEGER,
  status TEXT, address TEXT, eta_minutes INTEGER, confirmation_id TEXT UNIQUE,
  created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS order_items(
  order_id TEXT REFERENCES orders(id), dish_id TEXT, name TEXT, price INTEGER, quantity INTEGER);
CREATE TABLE IF NOT EXISTS chat_sessions(user_id INTEGER PRIMARY KEY, state TEXT);
"""


MIGRATIONS = [("users", "token_version", "INTEGER NOT NULL DEFAULT 0"),
              ("users", "require_approval", "INTEGER NOT NULL DEFAULT 0"),
              ("users", "recovery_hash", "TEXT NOT NULL DEFAULT ''"),
              ("confirmations", "approved_at", "REAL")]


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.db_path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def read():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def tx():
    """Serialised write transaction: commits on success, rolls back on any exception."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db() -> dict:
    """Create the schema and idempotently import the challenge dataset with its original ids."""
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        for table, column, kind in MIGRATIONS:  # upgrade databases made by the first version
            if column not in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    finally:
        conn.close()
    restaurants = json.loads((settings.data_dir / "restaurants.json").read_text())
    dishes = json.loads((settings.data_dir / "dishes.json").read_text())
    with tx() as c:
        c.executemany(
            "INSERT OR REPLACE INTO restaurants VALUES(:id,:name,:city,:cuisine,:description,:lat,:lng,"
            ":rating,:open_hours,:is_open,:price_band)", restaurants)
        c.executemany(
            "INSERT OR REPLACE INTO dishes VALUES(:id,:restaurant_id,:name,:veg_type,:jain_friendly,"
            ":spice_level,:allergens,:price,:prep_minutes,:rating)",
            [{**d, "allergens": json.dumps(d["allergens"])} for d in dishes])
        return {
            "restaurants": c.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0],
            "dishes": c.execute("SELECT COUNT(*) FROM dishes").fetchone()[0],
        }
