#!/sersr/bin/env python3
"""MYself_SINGH Universal Link Resolver Telegram bot.

Install: pip install "python-telegram-bot>=21,<23" requests
Run:     export BOT_TOKEN='YOUR_NEW_BOT_TOKEN'; python myself_singh_universal_link_resolver.py

This resolver follows HTTP reonireommts and common HTML/meta-refresh/JavaScript
continuations. It deliberately reports an error when it cannot verify a real
loaded destination; no resolver can guarantee support for every website, and
JavaScript-heavy/authenticated/anti-bot sites may fail without a real browser.
"""
from __future__ import annotations

import base64
import asyncio
import zipfile
import secrets
import string
import csv
import io
import html
import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional
from urllib.parse import urljoin, urlparse, parse_qs, unquote
from zoneinfo import ZoneInfo

import requests
try:
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, InputMediaPhoto
    from telegram.constants import ChatMemberStatus
    from telegram.ext import (
        Application, CallbackQueryHandler, CommandHandler, ContextTypes,
        MessageHandler, filters,
    )
except ImportError:
    # The integrated backend only needs the HTTP resolver. Telegram UI objects
    # are optional here because botsys.py owns the single polling process.
    InlineKeyboardButton = InlineKeyboardMarkup = Update = InputMediaPhoto = None
    Application = CallbackQueryHandler = CommandHandler = MessageHandler = filters = None
    class ChatMemberStatus:
        MEMBER = "member"
        ADMINISTRATOR = "administrator"
        OWNER = "creator"
        RESTRICTED = "restricted"
    class ContextTypes:
        DEFAULT_TYPE = object

# Mixed Unicode font styling for user-facing text. HTML tags, URLs and <code>
# content are kept unchanged so invite links and redeem codes remain copyable.
def font_mix(value):
    if not isinstance(value, str):
        return value
    import re as _re
    styles = ((0x1D400, 0x1D41A), (0x1D5D4, 0x1D5EE), (0x1D608, 0x1D622))
    def convert_word(word, style_index):
        upper, lower = styles[style_index]
        return ''.join(chr(upper + ord(ch) - ord('A')) if 'A' <= ch <= 'Z' else
                       chr(lower + ord(ch) - ord('a')) if 'a' <= ch <= 'z' else ch for ch in word)
    protected = _re.compile(r'(<[^>]+>|https?://[^\s<>]+|\b\w+@\w+\.\w+\b)', _re.I)
    pieces = protected.split(value)
    word_index = 0
    in_code = False
    result = []
    for piece in pieces:
        if not piece: continue
        if piece.startswith('<') and piece.endswith('>'):
            tag = piece.lower()
            if tag.startswith('<code') or tag.startswith('<pre'): in_code = True
            elif tag.startswith('</code') or tag.startswith('</pre'): in_code = False
            result.append(piece)
        elif in_code or piece.startswith(('http://', 'https://')):
            result.append(piece)
        else:
            def repl(match):
                nonlocal word_index
                word = match.group(0)
                styled = convert_word(word, word_index % 3)
                word_index += 1
                return styled
            result.append(_re.sub(r'[A-Za-z]+', repl, piece))
    return ''.join(result)

# =========================== CONFIGURATION ===========================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()  # Bot token is supplied only through the environment.
OWNER_ID = int(os.getenv("OWNER_ID", "6695382989"))
# All persistent bot state lives in separate SQLite files under ./data.
# Existing files are reused as-is; startup creates only missing files.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
BACKUP_DIR = BASE_DIR / "backups"  # ZIPs live outside data so they never enter another ZIP.
USERS_DB_PATH = DATA_DIR / "users_data.sqlite"
CODE_DB_PATH = DATA_DIR / "code.sqlite"
FORCE_JOIN_DB_PATH = DATA_DIR / "Force_join_channel.sqlite"
FREE_JOIN_DB_PATH = DATA_DIR / "Free_join_channel.sqlite"
BROADCAST_DB_PATH = DATA_DIR / "Broadcast.sqlite"
DB_PATH = str(USERS_DB_PATH)  # Kept as a readable startup-log value.
LEGACY_DB_PATH = Path(os.getenv("BOT_DB_PATH", str(BASE_DIR / "myself_link_resolver.sqlite3"))).expanduser()
TIMEZONE = ZoneInfo("Asia/Kolkata")
TIMEOUT_SECONDS = 25
MAX_REDIRECTS = 15
MAX_HTML_BYTES = 512 * 1024
MAX_CONTINUATIONS = 8

# ===================== EASY CUSTOMIZATION =====================
# Set False to disable a feature without removing its code.
ENABLE_CAPTCHA = True
ENABLE_TERMS = True
TERMS_VERSION = "1"
TERMS_TEXT = (
    "Only 3 Conditions 👹\n"
    "#give_respect_take_respect\n"
    "#do_not_bother_me_and_MYself 🧏🏻‍♂️!\n"
    "#obey_the_rules"
)
# Giveaway code claiming is limited to one successful claim per user per reset week.
# All weekly resets happen Saturday 00:00 Asia/Kolkata.
DEFAULT_GIVEAWAY_CODE_LENGTH = 10
MAX_GIVEAWAY_BATCH = 100

# Force-join configuration: ONLY the channel(s) listed here are required.
# Add/remove required channels in this list. The bot must be an administrator
# in each channel so Telegram can reliably report member status.
REQUIRED_CHATS = [
    ("@comeonjoinfriends", "https://t.me/comeonjoinfriends", "Channel"),
]
SUPPORT_URL = "https://t.me/Figdyxutsmgsutsfksfk_bot"
OPTIONAL_COMMUNITY_URL = "https://t.me/Friendshhipgroup"
WELCOME_IMAGE_URL = "https://i.ibb.co/m5z9k5gN/file-00000000f12071fa8b8a18fc6b32d937.png"

# Set these to the actual public image URLs from your reference image stack.
# Empty lists are safe: the bot sends the text response instead of a random photo.
# Add one or more direct HTTPS image URLs to each category list. Until you add
# category-specific URLs, the welcome image is used as a fallback so image sends
# never silently become text-only just because a stack is empty.
def _image_urls(env_name: str) -> list[str]:
    return [u.strip() for u in os.getenv(env_name, "").split(",") if u.strip().startswith(("https://", "http://"))]

# Exactly three image categories: Casual, Error, Admin.
IMAGE_STACKS: dict[str, list[str]] = {
    "casual": _image_urls("IMAGE_STACK_CASUAL") + _image_urls("IMAGE_STACK_SUCCESS"),
    "error": _image_urls("IMAGE_STACK_ERROR"),
    "admin": (_image_urls("IMAGE_STACK_ADMIN") + _image_urls("IMAGE_STACK_PREMIUM") +
              _image_urls("IMAGE_STACK_REFERRAL") + _image_urls("IMAGE_STACK_CREDITS")),
}
# Category sources used by the earlier bot version. These public GitHub repos
# supply separate Casual, Error, and Admin image stacks.
IMAGE_REPOSITORIES = {
    "casual": "https://api.github.com/repos/MYselfSINGH-2006/Casual-image",
    "error": "https://api.github.com/repos/MYselfSINGH-2006/Error-image",
    "admin": "https://api.github.com/repos/MYselfSINGH-2006/Admin-image",
}

# Reference price menu.
PREMIUM_PRICES = [("1 day", "₹10"), ("1 week", "₹30"), ("1 month", "₹100")]
CREDIT_PRICE = "₹1 per credit"

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("MYself_SINGH_UniversalLinkResolver")
DB_LOCK = threading.RLock()
SESSION = requests.Session()
# requests.Session.request does not accept max_redirects; configure it on the session.
SESSION.max_redirects = MAX_REDIRECTS
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/json,text/plain,video/*,audio/*,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
})

# =========================== DATABASE ===========================
def db() -> sqlite3.Connection:
    """Open the users database and attach the other four databases.

    Existing database files are never replaced. SQLite creates an attached
    database only if that individual file is missing.
    """
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(USERS_DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("ATTACH DATABASE ? AS code", (str(CODE_DB_PATH),))
    conn.execute("ATTACH DATABASE ? AS forcejoin", (str(FORCE_JOIN_DB_PATH),))
    conn.execute("ATTACH DATABASE ? AS freejoin", (str(FREE_JOIN_DB_PATH),))
    conn.execute("ATTACH DATABASE ? AS broadcast", (str(BROADCAST_DB_PATH),))
    return conn


def _table_columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    rows = conn.execute(f"PRAGMA {schema}.table_info({table})").fetchall()
    return [str(row[1]) for row in rows]


def migrate_legacy_database(conn: sqlite3.Connection) -> None:
    """One-time, non-destructive migration from the former single-file DB."""
    legacy = LEGACY_DB_PATH
    if not legacy.exists() or legacy.resolve() in {
        USERS_DB_PATH.resolve(), CODE_DB_PATH.resolve(), FORCE_JOIN_DB_PATH.resolve(),
        FREE_JOIN_DB_PATH.resolve(), BROADCAST_DB_PATH.resolve(),
    }:
        return
    migrated = conn.execute("SELECT value FROM settings WHERE key='legacy_split_migration_v1'").fetchone()
    if migrated:
        return
    try:
        conn.execute("ATTACH DATABASE ? AS legacy", (str(legacy),))
        table_map = {
            "users": ("main", "users"),
            "referrals": ("main", "referrals"),
            "chats": ("main", "chats"),
            "settings": ("main", "settings"),
            "giveaway_codes": ("code", "giveaway_codes"),
            "giveaway_claims": ("code", "giveaway_claims"),
        }
        copied = []
        for old_table, (target_schema, target_table) in table_map.items():
            old_columns = _table_columns(conn, "legacy", old_table)
            new_columns = _table_columns(conn, target_schema, target_table)
            common = [name for name in new_columns if name in old_columns]
            if not common:
                continue
            names = ",".join('"' + name + '"' for name in common)
            conn.execute(
                f"INSERT OR IGNORE INTO {target_schema}.{target_table} ({names}) "
                f"SELECT {names} FROM legacy.{old_table}"
            )
            copied.append(old_table)
        conn.execute(
            "INSERT INTO settings(key,value) VALUES('legacy_split_migration_v1',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (",".join(copied) or "checked",),
        )
        conn.commit()
        log.info("Legacy database migration checked; copied tables: %s", ", ".join(copied) or "none")
    except sqlite3.Error as exc:
        conn.rollback()
        log.exception("Legacy database migration failed; original file was left untouched: %s", exc)
        raise
    finally:
        try:
            conn.execute("DETACH DATABASE legacy")
        except sqlite3.Error:
            pass


def init_db() -> None:
    """Create only missing databases/tables; preserve every existing record."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # Touch each missing database independently. Existing files are not truncated.
    for path in (USERS_DB_PATH, CODE_DB_PATH, FORCE_JOIN_DB_PATH, FREE_JOIN_DB_PATH, BROADCAST_DB_PATH):
        if not path.exists():
            sqlite3.connect(str(path)).close()

    with DB_LOCK, db() as c:
        # DELETE journaling supports atomic transactions across attached DB files.
        for schema in ("main", "code", "forcejoin", "freejoin", "broadcast"):
            c.execute(f"PRAGMA {schema}.journal_mode=DELETE")

        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            free_credits INTEGER NOT NULL DEFAULT 1,
            bonus_credits INTEGER NOT NULL DEFAULT 0,
            premium_until TEXT,
            banned INTEGER NOT NULL DEFAULT 0,
            last_weekly_reset TEXT,
            referred_by INTEGER,
            verified_referral INTEGER NOT NULL DEFAULT 0,
            onboarding_required INTEGER NOT NULL DEFAULT 0,
            captcha_passed INTEGER NOT NULL DEFAULT 0,
            terms_version TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(referred_by) REFERENCES users(user_id)
        );
        CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inviter_id INTEGER NOT NULL,
            invitee_id INTEGER NOT NULL UNIQUE,
            rewarded INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(inviter_id) REFERENCES users(user_id),
            FOREIGN KEY(invitee_id) REFERENCES users(user_id)
        );
        CREATE TABLE IF NOT EXISTS chats (
            chat_id INTEGER PRIMARY KEY,
            chat_type TEXT,
            first_seen TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS referrals_inviter_idx ON referrals(inviter_id);

        CREATE TABLE IF NOT EXISTS code.giveaway_codes (
            code TEXT PRIMARY KEY,
            credits INTEGER NOT NULL CHECK(credits > 0),
            max_claims INTEGER NOT NULL CHECK(max_claims > 0),
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            week_key TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS code.giveaway_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            week_key TEXT NOT NULL,
            credits INTEGER NOT NULL,
            claimed_at TEXT NOT NULL,
            UNIQUE(code,user_id,week_key),
            FOREIGN KEY(code) REFERENCES giveaway_codes(code)
        );
        CREATE INDEX IF NOT EXISTS code.giveaway_claim_week_idx ON giveaway_claims(user_id,week_key);

        CREATE TABLE IF NOT EXISTS forcejoin.channels (
            chat_id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            added_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS freejoin.channels (
            chat_id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            added_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS freejoin.membership_checks (
            user_id INTEGER NOT NULL,
            chat_id TEXT NOT NULL,
            is_member INTEGER,
            checked_at TEXT NOT NULL,
            PRIMARY KEY(user_id,chat_id)
        );

        CREATE TABLE IF NOT EXISTS broadcast.broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            display_time TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            message_kind TEXT NOT NULL,
            sent_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            deleted_at TEXT
        );
        CREATE TABLE IF NOT EXISTS broadcast.broadcast_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            broadcast_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL,
            deleted INTEGER NOT NULL DEFAULT 0,
            delete_error TEXT,
            UNIQUE(broadcast_id,chat_id,message_id),
            FOREIGN KEY(broadcast_id) REFERENCES broadcasts(id)
        );
        CREATE INDEX IF NOT EXISTS broadcast.broadcast_message_lookup_idx
            ON broadcast_messages(broadcast_id,deleted);
        """)

        # Safe migrations for earlier versions of the users database.
        columns = set(_table_columns(c, "main", "users"))
        for name, declaration in (
            ("onboarding_required", "INTEGER NOT NULL DEFAULT 0"),
            ("captcha_passed", "INTEGER NOT NULL DEFAULT 0"),
            ("terms_version", "TEXT"),
        ):
            if name not in columns:
                c.execute(f"ALTER TABLE users ADD COLUMN {name} {declaration}")
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES('last_reset_week','')")

        # Preserve the previous built-in force-join channel on first install only.
        # A deliberate /rmchannel of the final channel must survive restarts.
        seed_flag = c.execute("SELECT value FROM settings WHERE key='force_join_seeded_v1'").fetchone()
        if not seed_flag:
            count = c.execute("SELECT COUNT(*) FROM forcejoin.channels").fetchone()[0]
            if count == 0:
                for chat_id, url, label in REQUIRED_CHATS:
                    c.execute(
                        "INSERT OR IGNORE INTO forcejoin.channels(chat_id,url,title,added_at) VALUES(?,?,?,?)",
                        (str(chat_id), url, label, now_local().isoformat(timespec="seconds")),
                    )
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('force_join_seeded_v1','1')")

        migrate_legacy_database(c)

def now_local() -> datetime:
    return datetime.now(TIMEZONE)


def iso_now() -> str:
    return now_local().isoformat(timespec="seconds")


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=TIMEZONE)
    except (TypeError, ValueError):
        return None


def current_week_key(dt: Optional[datetime] = None) -> str:
    """Key for the most recent Saturday 00:00 in Asia/Kolkata."""
    dt = dt or now_local()
    dt = dt.astimezone(TIMEZONE)
    days_since_sat = (dt.weekday() - 5) % 7
    reset = (dt - timedelta(days=days_since_sat)).replace(hour=0, minute=0, second=0, microsecond=0)
    return reset.date().isoformat()


def ensure_user(user_id: int, username: str = "", first_name: str = "", referrer: Optional[int] = None) -> bool:
    """Create user if missing; returns True only for a newly created account."""
    created = False
    with DB_LOCK, db() as c:
        row = c.execute("SELECT user_id FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            if referrer == user_id:
                referrer = None
            if referrer is not None and not c.execute("SELECT 1 FROM users WHERE user_id=?", (referrer,)).fetchone():
                referrer = None
            c.execute("""INSERT INTO users(user_id,username,first_name,free_credits,bonus_credits,
                       last_weekly_reset,referred_by,created_at,onboarding_required,captcha_passed,terms_version)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                      (user_id, username or "", first_name or "", 1, 0, current_week_key(), referrer, iso_now(),
                       1, 0 if ENABLE_CAPTCHA else 1, None if ENABLE_TERMS else TERMS_VERSION))
            created = True
            if referrer:
                c.execute("INSERT OR IGNORE INTO referrals(inviter_id,invitee_id,rewarded,created_at) VALUES(?,?,0,?)",
                          (referrer, user_id, iso_now()))
        else:
            c.execute("UPDATE users SET username=?, first_name=? WHERE user_id=?",
                      (username or "", first_name or "", user_id))
    return created


def apply_weekly_reset(user_id: int) -> None:
    key = current_week_key()
    with DB_LOCK, db() as c:
        row = c.execute("SELECT last_weekly_reset FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row and row["last_weekly_reset"] != key:
            c.execute("UPDATE users SET free_credits=1,last_weekly_reset=? WHERE user_id=?", (key, user_id))


def get_user(user_id: int) -> Optional[sqlite3.Row]:
    apply_weekly_reset(user_id)
    with DB_LOCK, db() as c:
        return c.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()


def premium_active(row: sqlite3.Row) -> bool:
    expiry = parse_dt(row["premium_until"])
    return bool(expiry and expiry > now_local())


def credit_balance(row: sqlite3.Row) -> int:
    return int(row["free_credits"]) + int(row["bonus_credits"])


def charge_one_credit(user_id: int) -> bool:
    """Atomically deduct one credit after verified success. False means no balance."""
    with DB_LOCK, db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT free_credits,bonus_credits,last_weekly_reset FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not row:
            c.rollback(); return False
        key = current_week_key()
        free = int(row["free_credits"])
        bonus = int(row["bonus_credits"])
        if row["last_weekly_reset"] != key:
            free = 1
            c.execute("UPDATE users SET free_credits=1,last_weekly_reset=? WHERE user_id=?", (key, user_id))
        if free + bonus <= 0:
            c.rollback(); return False
        if bonus > 0:
            c.execute("UPDATE users SET bonus_credits=bonus_credits-1 WHERE user_id=?", (user_id,))
        else:
            c.execute("UPDATE users SET free_credits=free_credits-1 WHERE user_id=?", (user_id,))
        c.commit()
        return True


def add_bonus_credits(user_id: int, amount: int) -> None:
    ensure_user(user_id)
    with DB_LOCK, db() as c:
        c.execute("UPDATE users SET bonus_credits=bonus_credits+? WHERE user_id=?", (amount, user_id))


def grant_premium(user_id: int, duration: timedelta) -> datetime:
    ensure_user(user_id)
    with DB_LOCK, db() as c:
        row = c.execute("SELECT premium_until FROM users WHERE user_id=?", (user_id,)).fetchone()
        existing = parse_dt(row["premium_until"] if row else None)
        start = existing if existing and existing > now_local() else now_local()
        expiry = start + duration
        c.execute("UPDATE users SET premium_until=? WHERE user_id=?", (expiry.isoformat(timespec="seconds"), user_id))
        return expiry


def set_banned(user_id: int, banned: bool) -> None:
    ensure_user(user_id)
    with DB_LOCK, db() as c:
        c.execute("UPDATE users SET banned=? WHERE user_id=?", (1 if banned else 0, user_id))


def add_chat(chat_id: int, chat_type: str) -> None:
    with DB_LOCK, db() as c:
        c.execute("INSERT OR IGNORE INTO chats(chat_id,chat_type,first_seen) VALUES(?,?,?)", (chat_id, chat_type, iso_now()))


def record_valid_referral(invitee_id: int) -> None:
    """Called only after a newly invited user completes verification."""
    with DB_LOCK, db() as c:
        c.execute("BEGIN IMMEDIATE")
        ref = c.execute("SELECT inviter_id,rewarded FROM referrals WHERE invitee_id=?", (invitee_id,)).fetchone()
        if not ref or ref["rewarded"]:
            c.commit(); return
        inviter_id = int(ref["inviter_id"])
        if inviter_id == invitee_id:
            c.execute("DELETE FROM referrals WHERE invitee_id=?", (invitee_id,)); c.commit(); return
        c.execute("UPDATE referrals SET rewarded=1 WHERE invitee_id=?", (invitee_id,))
        c.execute("UPDATE users SET verified_referral=1 WHERE user_id=?", (invitee_id,))
        rewarded_count = c.execute("SELECT COUNT(*) AS n FROM referrals WHERE inviter_id=? AND rewarded=1", (inviter_id,)).fetchone()["n"]
        # Give one bonus per each completed block of three; track blocks in settings.
        key = f"ref_blocks_{inviter_id}"
        old_row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        old_blocks = int(old_row["value"]) if old_row else 0
        new_blocks = int(rewarded_count) // 3
        if new_blocks > old_blocks:
            c.execute("UPDATE users SET bonus_credits=bonus_credits+? WHERE user_id=?", (new_blocks - old_blocks, inviter_id))
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(new_blocks)))
        c.commit()

# ====================== GIVEAWAY / ONBOARDING ======================
def user_onboarding_state(user_id: int):
    with DB_LOCK, db() as c:
        return c.execute("SELECT onboarding_required,captcha_passed,terms_version FROM users WHERE user_id=?", (user_id,)).fetchone()


def onboarding_complete(user_id: int) -> bool:
    row = user_onboarding_state(user_id)
    if not row or not row["onboarding_required"]:
        return True  # Existing users are grandfathered in.
    if ENABLE_CAPTCHA and not row["captcha_passed"]:
        return False
    if ENABLE_TERMS and row["terms_version"] != TERMS_VERSION:
        return False
    return True


def make_code(length: int = DEFAULT_GIVEAWAY_CODE_LENGTH) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(max(6, min(24, length))))


def create_giveaway_codes(count: int, credits: int, max_claims: int, admin_id: int) -> list[str]:
    if not (1 <= count <= MAX_GIVEAWAY_BATCH and 1 <= credits <= 100000 and 1 <= max_claims <= 100000):
        raise ValueError("Count, credits, or max claims is outside the allowed range.")
    made = []
    with DB_LOCK, db() as c:
        c.execute("BEGIN IMMEDIATE")
        for _ in range(count):
            for attempt in range(10):
                code = make_code()
                try:
                    c.execute("INSERT INTO giveaway_codes(code,credits,max_claims,created_by,created_at,week_key,active) VALUES(?,?,?,?,?,?,1)",
                              (code, credits, max_claims, admin_id, iso_now(), current_week_key()))
                    made.append(code)
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                c.rollback()
                raise RuntimeError("Could not generate a unique code; try again.")
        c.commit()
    return made


def redeem_giveaway_code(user_id: int, raw_code: str) -> tuple[bool, str]:
    code = re.sub(r"\s+", "", raw_code or "").upper()
    if not code or len(code) > 64:
        return False, "❌ Invalid or expired code."
    week = current_week_key()
    with DB_LOCK, db() as c:
        c.execute("BEGIN IMMEDIATE")
        prior = c.execute("SELECT 1 FROM giveaway_claims WHERE user_id=? AND week_key=? LIMIT 1", (user_id, week)).fetchone()
        if prior:
            c.rollback()
            return False, "❌ You can't claim code again!"
        item = c.execute("SELECT * FROM giveaway_codes WHERE code=?", (code,)).fetchone()
        if not item or not item["active"] or item["week_key"] != week:
            c.rollback()
            return False, "❌ Invalid or expired code."
        used = c.execute("SELECT COUNT(*) AS n FROM giveaway_claims WHERE code=? AND week_key=?", (code, week)).fetchone()["n"]
        if int(used) >= int(item["max_claims"]):
            c.rollback()
            return False, "❌ This code has reached its claim limit."
        # User is created before this function; update bonus balance and claim atomically.
        c.execute("UPDATE users SET bonus_credits=bonus_credits+? WHERE user_id=?", (int(item["credits"]), user_id))
        c.execute("INSERT INTO giveaway_claims(code,user_id,week_key,credits,claimed_at) VALUES(?,?,?,?,?)",
                  (code, user_id, week, int(item["credits"]), iso_now()))
        c.commit()
        return True, f"🎁 Code redeemed successfully! You received {int(item['credits'])} bonus credits."


def expire_old_giveaway_codes() -> None:
    # Lazy expiry is safe across restarts and does not depend on a running timer.
    with DB_LOCK, db() as c:
        c.execute("UPDATE giveaway_codes SET active=0 WHERE week_key<>?", (current_week_key(),))


def onboarding_keyboard(user_id: int) -> InlineKeyboardMarkup:
    row = user_onboarding_state(user_id)
    buttons = []
    if row and ENABLE_CAPTCHA and not row["captcha_passed"]:
        buttons.append([InlineKeyboardButton("🧩 Start CAPTCHA", callback_data="onboard_captcha")])
    elif row and ENABLE_TERMS and row["terms_version"] != TERMS_VERSION:
        buttons.append([InlineKeyboardButton("✅ Agree to Terms", callback_data="onboard_terms")])
    return InlineKeyboardMarkup(buttons)


async def prompt_onboarding(message, user_id: int):
    row = user_onboarding_state(user_id)
    if not row or not row["onboarding_required"]:
        return False
    if ENABLE_CAPTCHA and not row["captcha_passed"]:
        a, b = secrets.randbelow(8) + 2, secrets.randbelow(8) + 1
        expected = a + b
        # A wrong or stale challenge can be retried; expected answer lives in user_data.
        # message.get_bot_data is not needed; the handler sets this state when the button is used.
        await send_text_or_image(message, "🧩 <b>Quick verification</b>\nTap Start CAPTCHA to receive your challenge.", "casual",
                                 reply_markup=onboarding_keyboard(user_id))
        return True
    if ENABLE_TERMS and row["terms_version"] != TERMS_VERSION:
        await send_text_or_image(message, "📜 <b>Terms and Conditions</b>\n\n" + html.escape(TERMS_TEXT) + "\n\nTap Agree to continue.",
                                 "casual", reply_markup=onboarding_keyboard(user_id))
        return True
    return False


async def redeem_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, msg = update.effective_user, update.effective_message
    if not user or not msg: return
    ensure_user(user.id, user.username or "", user.first_name or "")
    if not context.args:
        await msg.reply_text("Usage: /redeem CODE"); return
    if not await require_join(update, context): return
    if not onboarding_complete(user.id):
        await prompt_onboarding(msg, user.id); return
    ok, text = redeem_giveaway_code(user.id, context.args[0])
    # Credit claims use the Admin image category; failed claims use Error.
    await send_text_or_image(msg, text, "admin" if ok else "error")


async def codecreate_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    try:
        # /codecreate CREDITS MAX_CLAIMS [COUNT]
        credits, max_claims = int(context.args[0]), int(context.args[1])
        count = int(context.args[2]) if len(context.args) > 2 else 1
        codes = create_giveaway_codes(count, credits, max_claims, user.id)
        code_lines = "\n".join(f"📋 <code>{html.escape(code)}</code>" for code in codes)
        await msg.reply_text(font_mix(f"🎁 Created {len(codes)} credit code(s). Each gives {credits} credits; max claims per code: {max_claims}.\nThey expire at the next Saturday 00:00 IST reset.\n\nCopy each code separately:\n") + code_lines, parse_mode="HTML")
    except (IndexError, ValueError):
        await msg.reply_text("Usage: /codecreate CREDITS MAX_CLAIMS [COUNT]\nExample: /codecreate 5 20 3")
    except Exception as exc:
        log.exception("Giveaway code generation failed")
        await msg.reply_text(f"❌ Could not create codes: {html.escape(str(exc))}")


async def codes_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    expire_old_giveaway_codes()
    with DB_LOCK, db() as c:
        rows = c.execute("SELECT g.code,g.credits,g.max_claims,g.week_key,g.active,COUNT(cl.id) AS used FROM giveaway_codes g LEFT JOIN giveaway_claims cl ON cl.code=g.code AND cl.week_key=g.week_key GROUP BY g.code ORDER BY g.created_at DESC LIMIT 50").fetchall()
    if not rows:
        await msg.reply_text("No giveaway codes found. Create one with /codecreate CREDITS MAX_CLAIMS [COUNT]."); return
    lines = ["🎟 <b>Giveaway codes</b>"]
    for r in rows:
        state = "ACTIVE" if r["active"] and r["week_key"] == current_week_key() else "EXPIRED/DISABLED"
        lines.append(f"<code>{html.escape(r['code'])}</code> — {r['credits']} credits — {r['used']}/{r['max_claims']} claims — {state}")
    await msg.reply_text("\n".join(lines), parse_mode="HTML")


async def codeclaims_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    if not context.args:
        await msg.reply_text("Usage: /codeclaims CODE"); return
    code = context.args[0].upper()
    with DB_LOCK, db() as c:
        item = c.execute("SELECT credits,max_claims,week_key,active FROM giveaway_codes WHERE code=?", (code,)).fetchone()
        claims = c.execute("SELECT user_id,credits,claimed_at FROM giveaway_claims WHERE code=? ORDER BY claimed_at DESC LIMIT 100", (code,)).fetchall()
    if not item:
        await msg.reply_text("❌ Code not found."); return
    lines = [f"🎟 <b>Claims for {html.escape(code)}</b>",
             f"Credits per claim: {item['credits']}",
             f"Claim limit: {item['max_claims']}",
             f"Week: {item['week_key']}",
             f"Status: {'Active' if item['active'] and item['week_key'] == current_week_key() else 'Expired/disabled'}",
             f"Recorded claims: {len(claims)}", ""]
    lines.extend(f"UID <code>{r['user_id']}</code> — {r['credits']} credits — {html.escape(r['claimed_at'])}" for r in claims)
    await msg.reply_text("\n".join(lines), parse_mode="HTML")


async def codeoff_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    if not context.args:
        await msg.reply_text("Usage: /codeoff CODE"); return
    code = context.args[0].upper()
    with DB_LOCK, db() as c:
        cur = c.execute("UPDATE giveaway_codes SET active=0 WHERE code=?", (code,))
    await msg.reply_text("✅ Code disabled." if cur.rowcount else "❌ Code not found.")


async def codeexport_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    with DB_LOCK, db() as c:
        rows = c.execute("SELECT g.code,g.credits,g.max_claims,g.week_key,g.active,COUNT(cl.id) AS used FROM giveaway_codes g LEFT JOIN giveaway_claims cl ON cl.code=g.code AND cl.week_key=g.week_key GROUP BY g.code ORDER BY g.created_at DESC").fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["code", "credits", "max_claims", "claims_used", "week_start", "active"])
    for r in rows:
        writer.writerow([r["code"], r["credits"], r["max_claims"], r["used"], r["week_key"], r["active"]])
    data = output.getvalue().encode("utf-8")
    from telegram import InputFile
    await msg.reply_document(document=InputFile(io.BytesIO(data), filename="MYself_SINGH_giveaway_codes.csv"), caption="📄 Giveaway code export")


async def userlist_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user: return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only."); return
    mode = context.args[0].lower() if context.args else "free"
    if mode not in ("free", "premium"):
        await msg.reply_text("Usage: /users free OR /users premium"); return
    with DB_LOCK, db() as c:
        if mode == "premium":
            rows = c.execute("SELECT user_id,username,first_name,premium_until FROM users WHERE premium_until IS NOT NULL ORDER BY user_id").fetchall()
            rows = [r for r in rows if premium_active(r)]
        else:
            rows = c.execute("SELECT user_id,username,first_name,premium_until FROM users ORDER BY user_id").fetchall()
            rows = [r for r in rows if not premium_active(r)]
    title = "💎 Premium users" if mode == "premium" else "🆓 Free users"
    if not rows:
        await msg.reply_text(title + "\nNo users found."); return
    # Split long outputs to stay within Telegram's message size limit.
    lines = [title + f"\nTotal: {len(rows)}\n"]
    for r in rows:
        label = ("@" + r["username"]) if r["username"] else (r["first_name"] or "No name")
        lines.append(f"{r['user_id']} — {html.escape(label)}")
    text_out = "\n".join(lines)
    for i in range(0, len(text_out), 3500):
        await msg.reply_text(text_out[i:i+3500], parse_mode="HTML")


# =========================== URL RESOLVER ===========================
class ResolveError(Exception):
    pass


def validate_url(url: str) -> str:
    url = (url or "").strip().strip("<>[](){}.,;\"'")
    p = urlparse(url)
    if p.scheme.lower() not in ("http", "https") or not p.hostname:
        raise ResolveError("Please send a valid HTTP or HTTPS URL.")
    if p.username or p.password:
        raise ResolveError("URLs containing embedded credentials are not supported.")
    if len(url) > 4096:
        raise ResolveError("That URL is too long.")
    return url


# VIPShort-first routing. These are the only hosts handled by this
# dedicated page inspector; other HTTP/HTTPS URLs go to the existing resolver.
VIPSHORT_HOSTS = {"link.vipshort.in", "m.vipshort.in"}
VIPSHORT_GET_LINK_BASE = "https://m.vipshort.in/"


def extract_vipshort_code(url: str) -> Optional[str]:
    """Return a short code only for the known VIPShort domains."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() not in ("http", "https") or host not in VIPSHORT_HOSTS:
        return None
    code = parsed.path.strip("/")
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,80}", code):
        raise ResolveError("The VIPShort URL does not contain a valid short code.")
    return code


def inspect_vipshort_get_page(code: str) -> tuple[str, str]:
    """Return the public VIPShort 5-second Get Link page, without clicking it.

    The user's manual browser session handles everything after this page.
    We deliberately do not submit /links/go, replay cookies/CSRF values, or
    extract the final destination from the protected form.
    """
    page_url = VIPSHORT_GET_LINK_BASE + code
    # Isolated session: cookies from different bot users are never shared.
    with requests.Session() as client:
        client.headers.update({
            "User-Agent": SESSION.headers.get("User-Agent", "Mozilla/5.0"),
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        })
        try:
            response = client.get(
                page_url,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=True,
            )
        except requests.RequestException as exc:
            raise ResolveError(f"VIPShort 5-second page could not be reached ({type(exc).__name__}).")

        try:
            if response.status_code != 200:
                raise ResolveError(f"VIPShort page returned HTTP {response.status_code}.")
            landed_url = response.url
            landed = (urlparse(landed_url).hostname or "").lower()
            if landed not in VIPSHORT_HOSTS:
                raise ResolveError("VIPShort redirected away before reaching its Get Link page.")
            content_type = response.headers.get("Content-Type", "").lower()
            if "html" not in content_type:
                raise ResolveError("VIPShort did not return an HTML Get Link page.")
            page = response.text[:MAX_HTML_BYTES]
        finally:
            response.close()

    low = page.lower()
    timer_match = re.search(r"counter_value\s*[:=]\s*['\"]?(\d+)", page, re.I)
    countdown = int(timer_match.group(1)) if timer_match else None
    has_get_button = bool(re.search(r"get[-_ ]?link", low))
    has_protected_form = bool(re.search(
        r"<form[^>]+action=[\"'](?:https?://[^/]+)?/links/go", page, re.I
    ))

    # VIPShort may create the countdown with JavaScript, so the literal
    # counter_value=5 marker is not guaranteed to exist in raw HTML.
    # A Get Link control plus the protected /links/go form identifies the
    # manual handoff page. We stop here and never submit that form.
    # Ignore any t.me link in the HTML; it may be VIPShort's own channel.
    if has_get_button and has_protected_form:
        return landed_url, "vipshort_countdown"

    details = [
        f"Countdown detected: {countdown if countdown is not None else 'no' }.",
        "Get Link button detected: " + ("yes." if has_get_button else "no."),
        "Protected Get Link form detected: " + ("yes." if has_protected_form else "no."),
    ]
    raise ResolveError("VIPShort 5-second Get Link page was not confirmed. " + " ".join(details))


def _is_vipshort_interstitial(url: str) -> bool:
    """Reject VIPShort's own channel and monetisation/interstitial pages as destinations."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/").lower()
    if host in {"link.vipshort.in", "m.vipshort.in", "loan.gpvadnagar.org"}:
        return True
    if host in {"t.me", "telegram.me"} and path in {"/vipshort_in", "/vipshort_in/"}:
        return True
    return False


def resolve_with_priority(input_url: str) -> tuple[str, str]:
    """Try the dedicated VIPShort resolver first, then fall back to the old HTTP resolver."""
    current = validate_url(input_url)
    code = extract_vipshort_code(current)
    if code is None:
        # All non-VIPShort HTTP/HTTPS links retain the original resolver behaviour.
        return resolve_link(current)

    new_error = None
    try:
        result = inspect_vipshort_get_page(code)
        # The confirmed m.vipshort.in countdown page is the intended handoff,
        # not a false final destination. Other VIPShort/interstitial URLs fail.
        if result[1] != "vipshort_countdown" and _is_vipshort_interstitial(result[0]):
            raise ResolveError("VIPShort returned its own interstitial/channel, not the requested Get Link page.")
        return result
    except ResolveError as exc:
        new_error = exc

    # The legacy HTTP resolver is strictly the fallback, never the first attempt.
    try:
        fallback = resolve_link(current)
        if _is_vipshort_interstitial(fallback[0]):
            raise ResolveError("The old resolver reached VIPShort's Telegram channel/interstitial, not the destination.")
        return fallback
    except ResolveError as old_error:
        raise ResolveError(
            "VIPShort resolver failed: " + str(new_error) +
            "\nOld HTTP resolver fallback also failed: " + str(old_error)
        )


class DestinationParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.candidates: list[str] = []
        self.meta_refresh: list[str] = []
        self.forms: list[tuple[str, str]] = []
        self._in_script = False
        self._script = []
        self.scripts: list[str] = []
        self._inputs: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag.lower() == "meta" and a.get("http-equiv", "").lower() == "refresh":
            content = a.get("content", "")
            m = re.search(r"url\s*=\s*['\"]?(.+?)['\"]?\s*$", content, re.I)
            if m: self.meta_refresh.append(m.group(1).strip(" '\""))
        if tag.lower() in ("a", "iframe", "frame", "source"):
            v = a.get("href") or a.get("src")
            if v: self.candidates.append(v)
        if tag.lower() == "form":
            action = a.get("action", "")
            if action: self.candidates.append(action)
        if tag.lower() == "input":
            name = a.get("name", "").lower()
            if name: self._inputs[name] = a.get("value", "")
        if tag.lower() == "script":
            self._in_script = True; self._script = []

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._in_script:
            self.scripts.append("".join(self._script)); self._in_script = False

    def handle_data(self, data):
        if self._in_script: self._script.append(data)


def extract_continuations(text: str, base_url: str) -> list[str]:
    parser = DestinationParser()
    try: parser.feed(text)
    except Exception: pass
    raw = list(parser.meta_refresh)
    # Common JS assignments, location redirects, window.open and URL strings.
    patterns = [
        r"(?:window\.)?location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]",
        r"location\.replace\(\s*['\"]([^'\"]+)['\"]\s*\)",
        r"window\.open\(\s*['\"]([^'\"]+)['\"]",
        r"(?:redirect|destination|targetUrl|target_url|continueUrl|continue_url)\s*[:=]\s*['\"]([^'\"]+)['\"]",
    ]
    for script in parser.scripts:
        for pat in patterns:
            raw.extend(re.findall(pat, script, re.I))
    # Hidden field commonly used by simple gate pages.
    go = parser._inputs.get("go")
    if go:
        try:
            decoded = base64.b64decode(go + "=" * (-len(go) % 4), validate=False).decode("utf-8", "ignore").strip()
            if decoded.startswith(("http://", "https://", "/")): raw.append(decoded)
        except Exception: pass
    # Avoid picking favicons, tracking pixels, images and arbitrary page links.
    out, seen = [], set()
    for item in raw:
        item = html.unescape(item.strip())
        if not item or item.startswith(("javascript:", "mailto:", "tel:", "#")): continue
        absolute = urljoin(base_url, item)
        p = urlparse(absolute)
        if p.scheme not in ("http", "https") or not p.hostname: continue
        if re.search(r"(?:favicon|apple-touch-icon|/images?/|\.png(?:$|\?)|\.jpe?g(?:$|\?)|\.gif(?:$|\?)|\.svg(?:$|\?)|\.webp(?:$|\?))", p.path, re.I): continue
        if absolute not in seen:
            seen.add(absolute); out.append(absolute)
    return out


def is_obvious_asset(url: str, content_type: str = "") -> bool:
    p = urlparse(url)
    path = p.path.lower()
    bad_ext = (".ico", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".woff2", ".ttf")
    if path.endswith(bad_ext) or "favicon" in path or "apple-touch-icon" in path:
        return True
    if content_type and any(x in content_type.lower() for x in ("image/", "text/css", "javascript", "font/")):
        return True
    return False


def verify_destination(url: str, previous_url: str) -> tuple[str, str]:
    """GET the candidate and verify useful content is actually returned."""
    try:
        r = SESSION.get(url, timeout=TIMEOUT_SECONDS, allow_redirects=True, stream=True)
    except requests.RequestException as e:
        raise ResolveError(f"Destination could not be fetched: {type(e).__name__}.")
    try:
        if r.status_code >= 400:
            raise ResolveError(f"Destination fetch failed (HTTP {r.status_code}).")
        final_url = r.url
        ctype = r.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if is_obvious_asset(final_url, ctype):
            raise ResolveError("The fetched result was an image, favicon, or unrelated asset—not a destination.")
        # Read a small amount to establish that body content arrives.
        try:
            chunk = next(r.iter_content(chunk_size=4096), b"")
        except requests.RequestException:
            raise ResolveError("The destination opened but its content could not be read.")
        if not chunk:
            raise ResolveError("The destination returned no readable content.")
        if ctype in ("text/html", "application/xhtml+xml", ""):
            sample = chunk.decode(r.encoding or "utf-8", "ignore").lower()
            if any(x in sample for x in ("just a moment...", "checking your browser", "enable javascript and cookies", "captcha", "verify you are human")):
                raise ResolveError("The website requires browser verification; no destination was verified.")
            # A final page is valid if it has substantive HTML; don't return same short gate page.
            if len(sample.strip()) < 40:
                raise ResolveError("The fetched page was empty or too short to verify.")
        return final_url, ctype or "unknown"
    finally:
        r.close()


def resolve_link(input_url: str) -> tuple[str, str]:
    """Follow HTTP redirects and exposed continuation links; verify fetched content."""
    current = validate_url(input_url)
    visited = set()
    for _ in range(MAX_CONTINUATIONS):
        if current in visited:
            raise ResolveError("A redirect loop was detected.")
        visited.add(current)
        try:
            r = SESSION.get(current, timeout=TIMEOUT_SECONDS, allow_redirects=True, stream=True)
        except requests.TooManyRedirects:
            raise ResolveError("Too many redirects were encountered.")
        except requests.RequestException as e:
            raise ResolveError(f"Could not fetch the link: {type(e).__name__}.")
        try:
            status = r.status_code
            if status >= 400:
                raise ResolveError(f"The link returned HTTP {status}.")
            landed = r.url
            ctype = r.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if is_obvious_asset(landed, ctype):
                raise ResolveError("The link resolved to an image or unrelated asset, not a destination.")
            if ctype and not any(x in ctype for x in ("text/html", "application/xhtml+xml")):
                try: chunk = next(r.iter_content(chunk_size=4096), b"")
                except requests.RequestException: chunk = b""
                if not chunk:
                    raise ResolveError("The destination returned no readable content.")
                return landed, ctype
            # Read only a bounded amount of HTML; close stream in finally.
            chunks, total = [], 0
            try:
                for chunk in r.iter_content(chunk_size=8192):
                    if not chunk: continue
                    chunks.append(chunk); total += len(chunk)
                    if total >= MAX_HTML_BYTES: break
            except requests.RequestException:
                raise ResolveError("The webpage content could not be fully fetched.")
            body = b"".join(chunks).decode(r.encoding or "utf-8", "replace")
        finally:
            r.close()
        if not body.strip():
            raise ResolveError("The destination returned an empty page.")
        low = body.lower()
        if any(x in low for x in ("checking your browser", "verify you are human", "captcha", "enable javascript and cookies")):
            raise ResolveError("The website requires browser verification; no destination was verified.")
        candidates = extract_continuations(body, landed)
        next_url = next((u for u in candidates if u not in visited and u != landed), None)
        if next_url:
            current = next_url
            continue
        # For a real HTML landing page, content must be substantive and not an obvious gate.
        if len(re.sub(r"<[^>]+>", "", body).strip()) < 20:
            raise ResolveError("No verified destination content was found on the page.")
        # Do not call an unchanged shortener URL a resolved destination.
        if landed == input_url and not body.strip():
            raise ResolveError("No destination was exposed by the page.")
        return landed, ctype or "text/html"
    raise ResolveError("Too many continuation pages; destination could not be verified.")

# =========================== UI HELPERS ===========================
def brand(text: str) -> str:
    return f"<b><span class=\"not-used\">MYself_SINGH</span></b>\n\n{text}"


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 Premium & Credits", callback_data="menu_premium")],
        [InlineKeyboardButton("🎁 Invite Friends", callback_data="menu_invite")],
        [InlineKeyboardButton("👥 Community", callback_data="menu_community")],
        [InlineKeyboardButton("📊 My Credits", callback_data="my_credits"), InlineKeyboardButton("❓ Help", callback_data="help")],
    ])


def premium_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🆓 Free Plan", callback_data="menu_free"), InlineKeyboardButton("💎 Paid Premium", callback_data="menu_paid")],
        [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")],
    ])


def free_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 Community", callback_data="menu_community"), InlineKeyboardButton("🎁 Invite", callback_data="menu_invite")],
        [InlineKeyboardButton("⬅️ Back", callback_data="menu_premium")],
    ])


def paid_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛒 Buy Premium / Credits", url=SUPPORT_URL)],
        [InlineKeyboardButton("⬅️ Back", callback_data="menu_premium")],
    ])


def community_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐 Open Community", url=OPTIONAL_COMMUNITY_URL)],
        [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")],
    ])


def join_keyboard(missing: list[tuple[str, str, str]]) -> InlineKeyboardMarkup:
    rows = []
    for _, url, label in missing:
        if url:
            rows.append([InlineKeyboardButton(f"📢 Join {label}", url=url)])
    rows.append([InlineKeyboardButton("✅ Verify Membership", callback_data="check_join")])
    return InlineKeyboardMarkup(rows)


def welcome_text(user_id: int) -> str:
    return ("Welcome to the bot made by <b>MYself_SINGH</b>!\n\n"
            "🔗 Send a link and I'll try to fetch and verify its real destination.\n"
            "✅ Successful verified fetch: 1 credit.\n"
            "❌ Failed fetch: error, no credit deducted.\n\n"
            f"Use the menu below to view your credits, invite friends, or explore premium.\n"
            f"Your user ID: <code>{user_id}</code>\n"
            "<i>STAY CONNECTED WITH OFFICIAL CHANNEL GIVEAWAY OF FREE CREDITS 🤗</i>")

async def _record_optional_memberships(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    """Observe optional-channel membership without ever blocking the user."""
    with DB_LOCK, db() as c:
        channels = c.execute("SELECT chat_id FROM freejoin.channels ORDER BY title").fetchall()
    for row in channels:
        channel_id = row["chat_id"]
        status_value = None
        try:
            member = await context.bot.get_chat_member(chat_id=channel_id, user_id=user_id)
            status_value = 1 if member.status in (
                ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER
            ) or (member.status == ChatMemberStatus.RESTRICTED and bool(getattr(member, "is_member", False))) else 0
        except Exception as exc:
            log.warning("Optional channel membership could not be checked for %s: %s", channel_id, exc)
        with DB_LOCK, db() as c:
            c.execute(
                "INSERT INTO freejoin.membership_checks(user_id,chat_id,is_member,checked_at) VALUES(?,?,?,?) "
                "ON CONFLICT(user_id,chat_id) DO UPDATE SET is_member=excluded.is_member,checked_at=excluded.checked_at",
                (user_id, str(channel_id), status_value, iso_now()),
            )


async def missing_required_chats(context: ContextTypes.DEFAULT_TYPE, user_id: int):
    missing = []
    with DB_LOCK, db() as c:
        required = c.execute("SELECT chat_id,url,title FROM forcejoin.channels ORDER BY title").fetchall()
    for row in required:
        chat_id, url, label = str(row["chat_id"]), row["url"], row["title"]
        try:
            member = await context.bot.get_chat_member(chat_id=chat_id, user_id=user_id)
            is_member = member.status in (ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
            if member.status == ChatMemberStatus.RESTRICTED:
                is_member = bool(getattr(member, "is_member", False))
            if not is_member:
                missing.append((chat_id, url, label))
        except Exception as exc:
            log.warning("Cannot check force-join membership for %s: %s", chat_id, exc)
            missing.append((chat_id, url, label))
    # Optional channels are checked and recorded, but never added to `missing`.
    await _record_optional_memberships(context, user_id)
    return missing


async def require_join(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False
    missing = await missing_required_chats(context, user.id)
    if missing:
        msg = ("❌ <b>Force-join verification required</b>\n\n"
               "Join the required channel below. After joining, tap <b>Verify Membership</b>.\n"
               "You can use the bot once Telegram confirms your membership.")
        if update.callback_query:
            await send_text_or_image(update.callback_query.message, msg, "error", reply_markup=join_keyboard(missing))
        elif update.effective_message:
            await send_text_or_image(update.effective_message, msg, "error", reply_markup=join_keyboard(missing))
        return False
    return True


def discover_repository_images() -> None:
    """Load public image assets from the three category repositories."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "MYself-SINGH-Link-Resolver"}
    for stack, api in IMAGE_REPOSITORIES.items():
        found = []
        try:
            rel = SESSION.get(api + "/releases", headers=headers, timeout=10)
            if rel.ok and isinstance(rel.json(), list):
                for release in rel.json():
                    for asset in release.get("assets", []):
                        name = str(asset.get("name", ""))
                        url = asset.get("browser_download_url", "")
                        if url.startswith("https://") and name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                            found.append(url)
            meta = SESSION.get(api, headers=headers, timeout=10)
            if meta.ok:
                info = meta.json()
                branch = info.get("default_branch", "main")
                tree = SESSION.get(api + "/git/trees/" + branch + "?recursive=1", headers=headers, timeout=12)
                if tree.ok:
                    owner_repo = api.split("/repos/", 1)[1]
                    from urllib.parse import quote
                    for item in tree.json().get("tree", []):
                        path = str(item.get("path", ""))
                        if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and not path.startswith("."):
                            found.append(f"https://raw.githubusercontent.com/{owner_repo}/{branch}/{quote(path, safe='/')}")
        except Exception as exc:
            log.warning("Could not load %s image repository: %s", stack, exc)
        IMAGE_STACKS[stack] = list(dict.fromkeys(IMAGE_STACKS.get(stack, []) + found))
        log.info("Image category loaded: %s=%d image(s)", stack, len(IMAGE_STACKS[stack]))


def _choose_stack_image(stack: str) -> str:
    # Legacy screen names map to the agreed three image categories.
    aliases = {"welcome": "casual", "success": "casual", "credits": "admin",
               "premium": "admin", "referral": "admin", "casual": "casual",
               "error": "error", "admin": "admin"}
    key = aliases.get(stack, "casual")
    urls = IMAGE_STACKS.get(key, [])
    if stack == "welcome" and WELCOME_IMAGE_URL:
        return WELCOME_IMAGE_URL
    if not urls and key != "casual":
        urls = IMAGE_STACKS.get("casual", [])
    if not urls and WELCOME_IMAGE_URL:
        return WELCOME_IMAGE_URL
    return secrets.choice(urls) if urls else ""


async def show_menu_from_button(query, text: str, markup: InlineKeyboardMarkup, parse_mode: Optional[str] = "HTML"):
    """Update text, photo, and buttons together when the user changes menu."""
    message = query.message
    if message is None:
        return
    data = getattr(query, "data", "") or ""
    if data in ("menu_invite", "menu_community"):
        stack = "admin"
    elif data in ("my_credits", "menu_free", "menu_premium", "menu_paid"):
        stack = "admin"
    elif data in ("admin", "admin_menu", "menu_admin"):
        stack = "admin"
    elif data in ("check_join", "verify_join"):
        stack = "error"
    elif data == "help":
        stack = "casual"
    else:
        stack = "casual"
    image_url = _choose_stack_image(stack)
    try:
        if image_url and message.photo:
            await query.edit_message_media(
                media=InputMediaPhoto(media=image_url, caption=font_mix(text), parse_mode=parse_mode or "HTML"),
                reply_markup=markup,
            )
            await _remember_menu(message.chat_id, message.message_id)
            return
        if image_url:
            try:
                await message.delete()
            except Exception:
                pass
            await query.get_bot().send_photo(chat_id=message.chat_id, photo=image_url,
                caption=text, parse_mode=parse_mode or "HTML", reply_markup=markup)
            return
        if message.photo:
            await query.edit_message_caption(caption=text, parse_mode=parse_mode or "HTML", reply_markup=markup)
        else:
            await query.edit_message_text(text=text, parse_mode=parse_mode or "HTML", reply_markup=markup,
                                          disable_web_page_preview=True)
    except Exception as exc:
        log.warning("Menu image update failed for stack=%s: %s", stack, exc)
        try:
            await message.delete()
        except Exception:
            pass
        await query.get_bot().send_message(chat_id=message.chat_id, text=text,
            parse_mode=parse_mode or "HTML", reply_markup=markup, disable_web_page_preview=True)


# Track the latest bot menu per chat so a new menu replaces the old one.
_MENU_MESSAGES = {}
_MENU_LOCK = threading.Lock()

async def _delete_previous_menu(bot, chat_id, keep_message_id=None):
    with _MENU_LOCK:
        old_id = _MENU_MESSAGES.get(chat_id)
        if old_id and old_id != keep_message_id:
            _MENU_MESSAGES.pop(chat_id, None)
        else:
            old_id = None
    if old_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
        except Exception as exc:
            log.debug("Previous menu could not be deleted chat=%s message=%s: %s", chat_id, old_id, exc)

async def _remember_menu(chat_id, message_id):
    with _MENU_LOCK:
        _MENU_MESSAGES[chat_id] = message_id

async def send_text_or_image(message, text: str, stack: str = "casual", reply_markup=None):
    """Send an image/text; menu messages replace the previous tracked menu."""
    text = font_mix(text)
    chat_id = getattr(getattr(message, "chat", None), "id", None)
    bot = message.get_bot()
    is_menu = reply_markup is not None and chat_id is not None
    if is_menu:
        await _delete_previous_menu(bot, chat_id)
    image_url = _choose_stack_image(stack)
    sent = None
    if image_url:
        try:
            sent = await message.reply_photo(photo=image_url, caption=text, parse_mode="HTML", reply_markup=reply_markup)
        except Exception as exc:
            log.warning("Photo send failed for stack=%s (%s); retrying as downloaded bytes", stack, exc)
            try:
                response = await __import__("asyncio").to_thread(
                    requests.get, image_url, timeout=TIMEOUT_SECONDS,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; MYself_SINGH_Bot/1.0)"},
                    allow_redirects=True,
                )
                response.raise_for_status()
                if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                    raise ValueError(f"Not an image response: {response.headers.get('Content-Type', '')}")
                photo = io.BytesIO(response.content)
                photo.name = "myself_singh_image.jpg"
                sent = await message.reply_photo(photo=photo, caption=text, parse_mode="HTML", reply_markup=reply_markup)
            except Exception:
                log.exception("Image delivery failed for category=%s url=%s", stack, image_url)
    else:
        log.error("No images available in category=%s (all image sources empty)", stack)
    if sent is None:
        sent = await message.reply_text(text, parse_mode="HTML", reply_markup=reply_markup, disable_web_page_preview=True)
    if is_menu and sent is not None:
        await _remember_menu(chat_id, sent.message_id)
    return sent


# =========================== HANDLERS ===========================
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, chat, msg = update.effective_user, update.effective_chat, update.effective_message
    if not user or not chat or not msg:
        return
    referrer = None
    if context.args:
        m = re.fullmatch(r"(?:ref_)?(\d+)", context.args[0].strip())
        if m:
            referrer = int(m.group(1))
    ensure_user(user.id, user.username or "", user.first_name or "", referrer)
    add_chat(chat.id, chat.type)
    row = get_user(user.id)
    if row and row["banned"]:
        await send_text_or_image(msg, "⛔ Your access to this bot has been restricted.", "error")
        return
    # As requested: /start shows only the welcome text + welcome image. Do not
    # force-join, show CAPTCHA, show Terms, or reveal the menu until the user acts.
    await send_text_or_image(msg, welcome_text(user.id), "welcome")


async def credits_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message: return
    ensure_user(update.effective_user.id, update.effective_user.username or "", update.effective_user.first_name or "")
    row = get_user(update.effective_user.id)
    if not row: return
    prem = parse_dt(row["premium_until"])
    prem_text = f"Active until {prem.strftime('%d %b %Y %H:%M %Z')}" if premium_active(row) and prem else "Not active"
    await update.effective_message.reply_text(
        f"🪙 <b>Your balance</b>\nFree credits: {row['free_credits']}\nBonus credits: {row['bonus_credits']}\nTotal: {credit_balance(row)}\nPremium: {prem_text}",
        parse_mode="HTML", reply_markup=main_menu())


async def referral_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message: return
    uid = update.effective_user.id
    ensure_user(uid, update.effective_user.username or "", update.effective_user.first_name or "")
    me = await context.bot.get_me()
    with DB_LOCK, db() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM referrals WHERE inviter_id=? AND rewarded=1", (uid,)).fetchone()["n"]
    link = f"https://t.me/{me.username}?start=ref_{uid}"
    await update.effective_message.reply_text(
        f"🎁 <b>Invite friends</b>\n\nYour link:\n<code>{html.escape(link)}</code>\n\n"
        f"Valid invites: {total}\nEvery 3 verified new users earn 1 bonus credit.\n\nShare it with people who have never started this bot.",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 Share invite", url=f"https://t.me/share/url?url={requests.utils.quote(link)}")], [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]]))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        await update.effective_message.reply_text(
            "🔗 <b>How to use</b>\nSend an HTTP/HTTPS link. VIPShort links are checked with the dedicated Get Link page inspector first; other links use the normal HTTP resolver.\n\n"
            "📲 <b>After fetching a link</b>\n"
            "~Open the link\n~Click \"Try again\"\n~Wait for 3 sec\n~Close ur browser\n~Open link again\n~ENJOY 🤗\n\n"
            "🪙 <b>Credits</b>\nThere are 2 ways to earn credits: Payment and Free tier. Choose wisely 🦾\n\n"
            "✅ Verified fetch: costs 1 credit.\n❌ Failure: shows an error and costs 0 credits.\n👑 Active premium bypasses credit deductions.\n\n"
            "Commands: /start /credits /referral /help /price\nAdmin: /list /grant /ban /unban /broadcast /rmbroadcast /forcech /french /rmchannel",
            parse_mode="HTML", reply_markup=main_menu())


async def price_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_message:
        prices = "\n".join(f"• Premium {period}: {price}" for period, price in PREMIUM_PRICES)
        await update.effective_message.reply_text(f"💎 <b>Prices</b>\n{prices}\n• Credits: {CREDIT_PRICE}\n\nTo purchase, contact support.", parse_mode="HTML", reply_markup=paid_menu())


async def admin_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message: return
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("⛔ Admin only."); return
    await update.effective_message.reply_text(
        "🛠 <b>Admin commands</b>\n/list — show this list\n"
        "/grant USER_ID 1day|1week|1month|2months [message]\n"
        "/grant USER_ID credits N [message]\n"
        "/ban USER_ID\n/unban USER_ID\n"
        "/broadcast — reply to a message to broadcast it\n/rmbroadcast — list/delete a saved broadcast by India time\n"
        "/forcech URL — add mandatory channel\n/french URL — add optional channel\n/rmchannel URL — remove channel\n/price — show prices\n\n"
        "Giveaways: /codecreate CREDITS MAX_CLAIMS [COUNT], /codes, /codeclaims CODE, /codeoff CODE, /codeexport, /redeem CODE\n"
        "User lists: /users free or /users premium",
        parse_mode="HTML")


async def grant_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message: return
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("⛔ Admin only."); return
    args = context.args
    if len(args) < 2:
        await update.effective_message.reply_text("Usage: /grant USER_ID 1day|1week|1month|2months [message] OR /grant USER_ID credits N [message]"); return
    try: target = int(args[0])
    except ValueError:
        await update.effective_message.reply_text("USER_ID must be numeric."); return
    note = " ".join(args[3:] if len(args) > 3 else args[2:])
    try:
        if args[1].lower() == "credits":
            if len(args) < 3: raise ValueError
            amount = int(args[2])
            if not 1 <= amount <= 100000: raise ValueError
            add_bonus_credits(target, amount)
            result = f"Granted {amount} bonus credits to <code>{target}</code>."
            user_note = f"🎁 Admin granted you {amount} bonus credits." + (f"\n\n{html.escape(note)}" if note else "")
        else:
            durations = {"1day": timedelta(days=1), "1week": timedelta(weeks=1), "1month": timedelta(days=30), "2months": timedelta(days=60)}
            if args[1].lower() not in durations: raise ValueError
            expiry = grant_premium(target, durations[args[1].lower()])
            result = f"Premium granted to <code>{target}</code> until {expiry.strftime('%d %b %Y %H:%M %Z')}."
            user_note = f"💎 Premium access has been granted until {expiry.strftime('%d %b %Y %H:%M %Z')}." + (f"\n\n{html.escape(note)}" if note else "")
        await update.effective_message.reply_text("✅ " + result, parse_mode="HTML")
        try:
            styled_note = font_mix(user_note)
            image_url = _choose_stack_image("admin")
            if image_url:
                try:
                    await context.bot.send_photo(chat_id=target, photo=image_url, caption=styled_note, parse_mode="HTML")
                except Exception:
                    await context.bot.send_message(chat_id=target, text=styled_note, parse_mode="HTML", disable_web_page_preview=True)
            else:
                await context.bot.send_message(chat_id=target, text=styled_note, parse_mode="HTML", disable_web_page_preview=True)
        except Exception as exc: log.info("Could not notify grant target %s: %s", target, exc)
    except (ValueError, IndexError):
        await update.effective_message.reply_text("Invalid grant. Use /list to see formats.")


async def ban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await set_ban_handler(update, context, True)

async def unban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await set_ban_handler(update, context, False)

async def set_ban_handler(update: Update, context: ContextTypes.DEFAULT_TYPE, banned: bool):
    if not update.effective_user or not update.effective_message: return
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("⛔ Admin only."); return
    try: target = int(context.args[0])
    except (IndexError, ValueError):
        await update.effective_message.reply_text(f"Usage: /{'ban' if banned else 'unban'} USER_ID"); return
    set_banned(target, banned)
    await update.effective_message.reply_text(("🚫 Banned " if banned else "✅ Unbanned ") + f"<code>{target}</code>", parse_mode="HTML")


def _next_unique_broadcast_time(conn: sqlite3.Connection) -> str:
    stamp = now_local().replace(microsecond=0)
    while True:
        value = stamp.strftime("%d/%m/%y,%H:%M:%S")
        if not conn.execute("SELECT 1 FROM broadcast.broadcasts WHERE display_time=?", (value,)).fetchone():
            return value
        stamp += timedelta(seconds=1)


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user or not update.effective_message:
        return
    if update.effective_user.id != OWNER_ID:
        await update.effective_message.reply_text("⛔ Admin only.")
        return
    msg = update.effective_message
    body = " ".join(context.args).strip()
    if not msg.reply_to_message and not body:
        await msg.reply_text("Reply to a message with /broadcast, or use /broadcast your message.")
        return

    with DB_LOCK, db() as c:
        recipients = [int(r[0]) for r in c.execute("SELECT chat_id FROM chats ORDER BY first_seen").fetchall()]
        display_time = _next_unique_broadcast_time(c)
        kind = "copy" if msg.reply_to_message else "text"
        cur = c.execute(
            "INSERT INTO broadcast.broadcasts(display_time,created_at,message_kind) VALUES(?,?,?)",
            (display_time, now_local().isoformat(timespec="seconds"), kind),
        )
        broadcast_id = int(cur.lastrowid)

    sent = failed = 0
    status = await msg.reply_text(f"📢 Broadcasting…\nTime: <code>{display_time}</code>", parse_mode="HTML")
    for target in recipients:
        try:
            if msg.reply_to_message:
                result = await context.bot.copy_message(
                    chat_id=target, from_chat_id=msg.chat_id,
                    message_id=msg.reply_to_message.message_id,
                )
                message_id = int(result.message_id)
            else:
                result = await context.bot.send_message(chat_id=target, text=body)
                message_id = int(result.message_id)
            with DB_LOCK, db() as c:
                c.execute(
                    "INSERT OR IGNORE INTO broadcast.broadcast_messages(broadcast_id,chat_id,message_id) VALUES(?,?,?)",
                    (broadcast_id, target, message_id),
                )
            sent += 1
        except Exception as exc:
            failed += 1
            log.debug("Broadcast failed to %s: %s", target, exc)
        await asyncio.sleep(0.05)

    with DB_LOCK, db() as c:
        c.execute("UPDATE broadcast.broadcasts SET sent_count=?,failed_count=? WHERE id=?", (sent, failed, broadcast_id))
    await status.edit_text(
        f"📢 Broadcast finished.\n✅ Sent: {sent}\n❌ Failed: {failed}\n\n"
        f"To delete it later, use:\n<code>/rmbroadcast {display_time}</code>",
        parse_mode="HTML",
    )


async def rmbroadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only.")
        return
    if not context.args:
        with DB_LOCK, db() as c:
            rows = c.execute(
                "SELECT display_time,sent_count,failed_count FROM broadcast.broadcasts "
                "ORDER BY id DESC LIMIT 20"
            ).fetchall()
        if not rows:
            await msg.reply_text("No saved broadcasts found.")
            return
        lines = ["🗂 <b>Recent broadcasts</b>", "Use <code>/rmbroadcast dd/mm/yy,HH:MM:SS</code> to delete one.", ""]
        lines.extend(f"<code>{r['display_time']}</code> — sent {r['sent_count']}, failed {r['failed_count']}" for r in rows)
        await msg.reply_text("\n".join(lines), parse_mode="HTML")
        return

    supplied = " ".join(context.args).strip()
    try:
        parsed = datetime.strptime(supplied, "%d/%m/%y,%H:%M:%S").replace(tzinfo=TIMEZONE)
        display_time = parsed.strftime("%d/%m/%y,%H:%M:%S")
    except ValueError:
        await msg.reply_text("Invalid time. Use exactly: <code>/rmbroadcast dd/mm/yy,00:00:00</code>", parse_mode="HTML")
        return

    with DB_LOCK, db() as c:
        item = c.execute("SELECT id FROM broadcast.broadcasts WHERE display_time=?", (display_time,)).fetchone()
        if not item:
            await msg.reply_text("❌ No broadcast found for that India time. Use /rmbroadcast to view saved times.")
            return
        broadcast_id = int(item["id"])
        targets = c.execute(
            "SELECT id,chat_id,message_id FROM broadcast.broadcast_messages "
            "WHERE broadcast_id=? AND deleted=0 ORDER BY id", (broadcast_id,)
        ).fetchall()

    deleted = failed = 0
    for row in targets:
        try:
            await context.bot.delete_message(chat_id=int(row["chat_id"]), message_id=int(row["message_id"]))
            with DB_LOCK, db() as c:
                c.execute("UPDATE broadcast.broadcast_messages SET deleted=1,delete_error=NULL WHERE id=?", (row["id"],))
            deleted += 1
        except Exception as exc:
            with DB_LOCK, db() as c:
                c.execute(
                    "UPDATE broadcast.broadcast_messages SET delete_error=? WHERE id=?",
                    (str(exc)[:500], row["id"]),
                )
            failed += 1
        await asyncio.sleep(0.04)

    with DB_LOCK, db() as c:
        remaining = c.execute(
            "SELECT COUNT(*) FROM broadcast.broadcast_messages WHERE broadcast_id=? AND deleted=0",
            (broadcast_id,),
        ).fetchone()[0]
        if remaining == 0:
            c.execute("UPDATE broadcast.broadcasts SET deleted_at=? WHERE id=?", (iso_now(), broadcast_id))
    await msg.reply_text(
        f"🗑 <b>Broadcast deletion finished</b>\nTime: <code>{display_time}</code>\n"
        f"✅ Deleted: {deleted}\n❌ Could not delete: {failed}\n\n"
        "Telegram may reject deletion when the message is too old or the chat no longer allows it.",
        parse_mode="HTML",
    )


def _channel_reference(raw: str) -> tuple[str, str]:
    raw = (raw or "").strip().strip(",")
    if not raw:
        raise ValueError("Provide a public Telegram channel URL or @username.")
    if raw.startswith("@"):
        username = raw[1:]
    else:
        parsed = urlparse(raw if "://" in raw else "https://" + raw)
        if (parsed.hostname or "").lower() not in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}:
            raise ValueError("Use a t.me channel URL or @username.")
        parts = [part for part in parsed.path.split("/") if part]
        if not parts or parts[0].startswith(("+", "joinchat")):
            raise ValueError("Private invite links cannot be resolved by username. Add the bot to the channel and use its public @username or numeric chat ID.")
        username = parts[0]
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        raise ValueError("That does not look like a public Telegram channel username.")
    return "@" + username, "https://t.me/" + username


async def _add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE, kind: str):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only.")
        return
    raw = " ".join(context.args).strip()
    try:
        reference, public_url = _channel_reference(raw)
        chat = await context.bot.get_chat(reference)
        bot_user = await context.bot.get_me()
        bot_member = await context.bot.get_chat_member(chat_id=chat.id, user_id=bot_user.id)
        if bot_member.status not in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            await msg.reply_text("❌ I must be an administrator in that channel before I can check member status.")
            return
        schema = "forcejoin" if kind == "force" else "freejoin"
        with DB_LOCK, db() as c:
            c.execute(
                f"INSERT INTO {schema}.channels(chat_id,url,title,added_at) VALUES(?,?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET url=excluded.url,title=excluded.title",
                (str(chat.id), public_url, chat.title or reference, iso_now()),
            )
        label = "mandatory force-join" if kind == "force" else "optional free-join"
        await msg.reply_text(f"✅ Added <b>{html.escape(chat.title or reference)}</b> to the {label} list.\nURL: {html.escape(public_url)}", parse_mode="HTML")
    except ValueError as exc:
        await msg.reply_text(f"❌ {html.escape(str(exc))}", parse_mode="HTML")
    except Exception as exc:
        await msg.reply_text(
            "❌ Could not add that channel. Make sure the bot is already an administrator and the channel has a public username.\n"
            + html.escape(str(exc)[:400]), parse_mode="HTML",
        )


async def forcech_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _add_channel(update, context, "force")


async def french_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _add_channel(update, context, "free")


async def rmchannel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user = update.effective_message, update.effective_user
    if not msg or not user:
        return
    if user.id != OWNER_ID:
        await msg.reply_text("⛔ Admin only.")
        return
    raw = " ".join(context.args).strip()
    if not raw:
        await msg.reply_text("Usage: /rmchannel URL")
        return
    chat_id = None
    normalized_url = None
    try:
        reference, normalized_url = _channel_reference(raw)
        chat = await context.bot.get_chat(reference)
        chat_id = str(chat.id)
    except Exception:
        # Still allow removal by the exact saved public URL if Telegram lookup fails.
        if raw.startswith("@"):
            normalized_url = "https://t.me/" + raw[1:]
        elif "t.me/" in raw:
            normalized_url = raw.split("?", 1)[0].rstrip("/")
    removed = 0
    with DB_LOCK, db() as c:
        for schema in ("forcejoin", "freejoin"):
            if chat_id:
                cur = c.execute(f"DELETE FROM {schema}.channels WHERE chat_id=? OR url=?", (chat_id, normalized_url or ""))
            elif normalized_url:
                cur = c.execute(f"DELETE FROM {schema}.channels WHERE url=?", (normalized_url,))
            else:
                cur = c.execute(f"DELETE FROM {schema}.channels WHERE url=?", (raw,))
            removed += max(cur.rowcount, 0)
    if removed:
        await msg.reply_text(f"✅ Removed channel from {removed} saved list entr{'y' if removed == 1 else 'ies'}.")
    else:
        await msg.reply_text("❌ That channel URL was not found in either channel database.")


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q: return
    await q.answer()
    uid = q.from_user.id
    ensure_user(uid, q.from_user.username or "", q.from_user.first_name or "")
    row = get_user(uid)
    if row and row["banned"]:
        await q.message.reply_text("⛔ Your access to this bot has been restricted."); return
    data = q.data or ""
    # Enforce the required channel before any menu/onboarding action, except the
    # membership recheck itself. This prevents buttons from bypassing force-join.
    if data != "check_join":
        missing = await missing_required_chats(context, uid)
        if missing:
            text = ("❌ <b>Force-join verification required</b>\n\n"
                    "Join the required channel below, then tap <b>Verify Membership</b>.")
            try:
                await q.message.edit_reply_markup(reply_markup=None)
            except Exception:
                pass
            await send_text_or_image(q.message, text, "error", reply_markup=join_keyboard(missing))
            return
    if data.startswith("captcha:"):
        row = user_onboarding_state(uid)
        if not row or not row["onboarding_required"]:
            await q.message.reply_text("✅ Verification already complete."); return
        try:
            chosen = int(data.split(":", 1)[1])
        except ValueError:
            await q.message.reply_text("❌ Please retry verification."); return
        # Challenge is generated as a three-option multiple choice. The correct option is
        # the sum, while nearby choices are distractors; validate by checking callback state.
        expected = context.user_data.get("captcha_expected")
        if expected is None:
            # Recover gracefully after a bot restart by issuing a fresh challenge.
            a, b = secrets.randbelow(8) + 2, secrets.randbelow(8) + 1
            expected = a + b
            context.user_data["captcha_expected"] = expected
            a, b = expected - 1, 1
            # Show the actual arithmetic task, not unexplained answer numbers.
            choices = [expected, expected + 2, max(0, expected - 2)]
            secrets.SystemRandom().shuffle(choices)
            await send_text_or_image(q.message, f"🧩 <b>Quick verification</b>\nWhat is {a} + {b}?\nTap the matching answer.", "casual", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(str(v), callback_data=f"captcha:{v}") for v in choices]]))
            return
        if chosen != int(expected):
            context.user_data.pop("captcha_expected", None)
            await send_text_or_image(q.message, "❌ Incorrect answer. Try again.", "error")
            await prompt_onboarding(q.message, uid)
            return
        context.user_data.pop("captcha_expected", None)
        with DB_LOCK, db() as c:
            c.execute("UPDATE users SET captcha_passed=1 WHERE user_id=?", (uid,))
        if ENABLE_TERMS:
            await send_text_or_image(q.message, "📜 <b>Terms and Conditions</b>\n\n" + html.escape(TERMS_TEXT), "casual", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Agree to Terms", callback_data="onboard_terms")]]))
        else:
            await q.message.reply_text("✅ Verification complete.", reply_markup=main_menu())
    elif data == "onboard_captcha":
        row = user_onboarding_state(uid)
        if row and row["onboarding_required"]:
            a, b = secrets.randbelow(8) + 2, secrets.randbelow(8) + 1
            expected = a + b
            context.user_data["captcha_expected"] = expected
            choices = [expected, expected + 2, max(0, expected - 2)]
            secrets.SystemRandom().shuffle(choices)
            await send_text_or_image(q.message, f"🧩 <b>Quick verification</b>\nWhat is {a} + {b}?\nTap the matching answer.", "casual", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(str(v), callback_data=f"captcha:{v}") for v in choices]]))
    elif data == "onboard_terms":
        row = user_onboarding_state(uid)
        if not row or not row["onboarding_required"]:
            await q.message.reply_text("✅ Verification already complete."); return
        if ENABLE_CAPTCHA and not row["captcha_passed"]:
            await q.message.reply_text("🧩 Please complete CAPTCHA first."); return
        with DB_LOCK, db() as c:
            c.execute("UPDATE users SET terms_version=? WHERE user_id=?", (TERMS_VERSION, uid))
        # Referral is considered successful only after the invitee has joined,
        # passed CAPTCHA, and accepted the Terms.
        record_valid_referral(uid)
        await send_text_or_image(q.message, "✅ Terms accepted. Your invitation is now successful and you can use the bot.", "casual", reply_markup=main_menu())
    elif data == "check_join":
        missing = await missing_required_chats(context, uid)
        if missing:
            await q.message.reply_text("❌ You still need to join the <b>required channel</b>.", parse_mode="HTML", reply_markup=join_keyboard(missing))
        else:
            if not onboarding_complete(uid):
                await prompt_onboarding(q.message, uid)
            else:
                record_valid_referral(uid)
                await send_text_or_image(q.message, "✅ Membership verified. You can use the bot now.", "casual", reply_markup=main_menu())
    elif data == "menu_back":
        if not onboarding_complete(uid):
            await prompt_onboarding(q.message, uid)
            return
        await show_menu_from_button(q, welcome_text(uid), main_menu())
    elif data == "menu_premium":
        await show_menu_from_button(q, "💎 <b>Premium & Credits</b>\n\nThere are 2 ways to earn credits: Payment and Free tier. Choose wisely 🦾\n\nChoose an option:", premium_menu())
    elif data == "menu_free":
        await show_menu_from_button(q, "🆓 <b>Free plan</b>\nThere are 2 ways to earn credits: Payment and Free tier. Choose wisely 🦾\n\n1 free credit per week. Earn bonus credits by inviting 3 verified new users.", free_menu())
    elif data == "menu_paid":
        await show_menu_from_button(q, "💎 <b>Premium</b>\n\nThere are 2 ways to earn credits: Payment and Free tier. Choose wisely 🦾\n\n1 day — ₹10\n1 week — ₹30\n1 month — ₹100\nCredits — ₹1 each\nTap Buy to contact support.", paid_menu())
    elif data == "menu_community":
        community_text = (
            "👥 <b>Community</b>\n\n"
            "To be a part of our community, you need to prove yourself worthy!\n\n"
            "🎁 For earning credits:\n"
            "• Prove yourself.\n"
            "• Drop a message in the community.\n\n"
            "👑 Direct order: Community Owner & MYself_SINGH"
        )
        await show_menu_from_button(q, community_text, community_menu())
    elif data == "menu_invite":
        class Fake: pass
        # Share the referral information directly from callback.
        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start=ref_{uid}"
        with DB_LOCK, db() as c:
            total = c.execute("SELECT COUNT(*) AS n FROM referrals WHERE inviter_id=? AND rewarded=1", (uid,)).fetchone()["n"]
        await show_menu_from_button(q, f"🎁 <b>Invite friends</b>\n\n<code>{html.escape(link)}</code>\n\nValid invites: {total}\nEvery 3 verified new users earn 1 bonus credit.", InlineKeyboardMarkup([[InlineKeyboardButton("📤 Share invite", url=f"https://t.me/share/url?url={requests.utils.quote(link)}")], [InlineKeyboardButton("⬅️ Back", callback_data="menu_back")]]))
    elif data == "my_credits":
        row = get_user(uid)
        if row:
            prem = parse_dt(row["premium_until"])
            prem_text = f"Active until {prem.strftime('%d %b %Y %H:%M %Z')}" if premium_active(row) and prem else "Not active"
            await show_menu_from_button(q, f"🪙 <b>Your balance</b>\nThere are 2 ways to earn credits: Payment and Free tier. Choose wisely 🦾\n\nFree credits: {row['free_credits']}\nBonus credits: {row['bonus_credits']}\nTotal: {credit_balance(row)}\nPremium: {prem_text}", main_menu())
    elif data == "help":
        await show_menu_from_button(q, "❓ <b>How to use</b>\nSend an HTTP/HTTPS link. A verified successful fetch costs 1 credit; failures show an error and cost nothing. Active premium bypasses deductions.", main_menu())


async def credits_command_from_callback(q, context):
    row = get_user(q.from_user.id)
    if not row: return
    prem = parse_dt(row["premium_until"])
    prem_text = f"Active until {prem.strftime('%d %b %Y %H:%M %Z')}" if premium_active(row) and prem else "Not active"
    await q.message.reply_text(f"🪙 <b>Your balance</b>\nFree credits: {row['free_credits']}\nBonus credits: {row['bonus_credits']}\nTotal: {credit_balance(row)}\nPremium: {prem_text}", parse_mode="HTML", reply_markup=main_menu())


async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat or not msg.text: return
    ensure_user(user.id, user.username or "", user.first_name or "")
    add_chat(chat.id, chat.type)
    row = get_user(user.id)
    if row and row["banned"]:
        await msg.reply_text("⛔ Your access to this bot has been restricted."); return
    if not await require_join(update, context): return
    if not onboarding_complete(user.id):
        await prompt_onboarding(msg, user.id); return
    await _delete_previous_menu(context.bot, chat.id)
    urls = re.findall(r"https?://[^\s<>]+", msg.text, re.I)
    if not urls:
        await send_text_or_image(msg, "⚠️ Please send a valid HTTP/HTTPS URL.", "error"); return
    url = urls[0].rstrip(".,;!?)\"]}")
    row = get_user(user.id)
    is_premium = bool(row and premium_active(row))
    if not is_premium and (not row or credit_balance(row) <= 0):
        await send_text_or_image(msg, "🪙 <b>No credits remaining.</b>\nYour next free credit arrives at the Saturday reset. You can invite friends or explore premium.", "error", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💎 Premium & Credits", callback_data="menu_premium")], [InlineKeyboardButton("🎁 Invite", callback_data="menu_invite")]]))
        return
    status = await msg.reply_text("🔎 Fetching and verifying the destination…")
    try:
        destination, content_type = await __import__("asyncio").to_thread(resolve_with_priority, url)
        # Charge only after the resolver verifies content. Premium bypasses the charge.
        if not is_premium:
            if not charge_one_credit(user.id):
                await status.edit_text("🪙 No credits remaining. Please try again after receiving credits.", reply_markup=main_menu()); return
        row = get_user(user.id)
        balance = credit_balance(row) if row else 0
        if content_type == "vipshort_countdown":
            text = ("✅ <b>VIPShort 5-second page found!</b>\n\n"
                    "Open the page below. Wait for its countdown, then press <b>Get Link</b> manually. "
                    "Complete any remaining steps in your browser.\n\n"
                    + ("👑 Premium active — no credit deducted." if is_premium else "🪙 1 credit deducted for reaching the Get Link page.")
                    + f"\n🪙 Remaining credits: {balance}")
        else:
            text = ("✅ <b>Destination fetched and verified</b>\n\n"
                    "⚠️ <b>Follow these steps to open the link:</b>\n"
                    "~Open the link\n~Click \"Try again\"\n~Wait for 3 sec\n~Close ur browser\n~Open link again\n~ENJOY 🤗\n\n"
                    f"<b>Content type:</b> {html.escape(content_type)}\n"
                    + ("👑 Premium active — no credit deducted." if is_premium else "🪙 1 credit deducted for successful fetch.")
                    + f"\n🪙 Remaining credits: {balance}")
        try:
            await status.delete()
        except Exception:
            pass
        open_label = "🔗 Open 5-second page" if content_type == "vipshort_countdown" else "🔗 Open destination"
        await send_text_or_image(msg, text, "success", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(open_label, url=destination)], [InlineKeyboardButton("🏠 Menu", callback_data="menu_back")]]))
    except ResolveError as exc:
        try:
            await status.delete()
        except Exception:
            pass
        await send_text_or_image(msg, f"❌ <b>Fetch failed</b>\n\n{html.escape(str(exc))}\n\n🪙 No credit deducted.", "error", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Try again", callback_data="help")], [InlineKeyboardButton("🏠 Menu", callback_data="menu_back")]]))
    except Exception as exc:
        log.exception("Unexpected resolver failure")
        try: await status.edit_text("❌ <b>Fetch failed due to an unexpected error.</b>\n\n🪙 No credit deducted.", parse_mode="HTML")
        except Exception: pass

# ======================== DAILY DATA BACKUPS ========================
def create_data_backup() -> Path:
    """Create a consistent ZIP snapshot containing only data/*.sqlite files.

    Each live SQLite database is snapshotted with SQLite's backup API (so WAL
    content is included safely). The temporary snapshot is then zipped under
    the single top-level data/ directory. Old ZIPs are pruned only after the
    new archive has been completed successfully.
    """
    import tempfile

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = now_local().strftime("%Y-%m-%d_%H-%M-%S_IST")
    target = BACKUP_DIR / f"data_backup_{stamp}.zip"
    temp_target = BACKUP_DIR / f".{target.name}.tmp"
    database_paths = (
        USERS_DB_PATH, CODE_DB_PATH, FORCE_JOIN_DB_PATH,
        FREE_JOIN_DB_PATH, BROADCAST_DB_PATH,
    )

    with DB_LOCK, tempfile.TemporaryDirectory(prefix="data_backup_", dir=str(BACKUP_DIR)) as temp_dir:
        snapshot_dir = Path(temp_dir) / "data"
        snapshot_dir.mkdir()
        # Use the SQLite backup API per database; this includes committed WAL
        # pages and avoids copying a live database file while it is changing.
        for source_path in database_paths:
            if not source_path.exists():
                continue
            snapshot_path = snapshot_dir / source_path.name
            source = sqlite3.connect(str(source_path), timeout=30)
            destination = sqlite3.connect(str(snapshot_path), timeout=30)
            try:
                source.backup(destination, pages=256, sleep=0.05)
            finally:
                destination.close()
                source.close()

        try:
            with zipfile.ZipFile(temp_target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for snapshot_path in sorted(snapshot_dir.iterdir()):
                    if snapshot_path.is_file():
                        archive.write(snapshot_path, arcname=str(Path("data") / snapshot_path.name))
            # Validate the archive before publishing it.
            with zipfile.ZipFile(temp_target, "r") as archive:
                bad_member = archive.testzip()
                if bad_member:
                    raise RuntimeError(f"Backup ZIP validation failed at {bad_member}")
            temp_target.replace(target)
        except Exception:
            try:
                temp_target.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    backups = sorted(BACKUP_DIR.glob("data_backup_*.zip"), key=lambda item: item.stat().st_mtime, reverse=True)
    for old in backups[3:]:
        try:
            old.unlink()
        except OSError as exc:
            log.warning("Could not remove old backup %s: %s", old, exc)
    return target


async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Create and send an immediate data-only backup (admin only)."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return
    if user.id != OWNER_ID:
        await message.reply_text("⛔ Admin only.")
        return

    status = await message.reply_text("⏳ Creating a safe database backup...")
    try:
        archive_path = await asyncio.to_thread(create_data_backup)
        with archive_path.open("rb") as handle:
            await context.bot.send_document(
                chat_id=message.chat_id,
                document=handle,
                filename=archive_path.name,
                caption=(
                    "🗄 <b>Immediate data backup</b>\n"
                    f"Time: {now_local().strftime('%d/%m/%y %H:%M:%S')} IST\n"
                    "Contents: data/ folder only\n"
                    "Retention: latest 3 ZIP backups"
                ),
                parse_mode="HTML",
            )
        try:
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        log.exception("Manual data backup failed")
        error_text = html.escape(str(exc)[:700])
        try:
            await status.edit_text(f"⚠️ Backup failed: {error_text}", parse_mode="HTML")
        except Exception:
            await message.reply_text(f"⚠️ Backup failed: {error_text}", parse_mode="HTML")


async def daily_backup_loop(application: Application) -> None:
    """Run once at the next midnight in Asia/Kolkata, independent of host TZ."""
    while True:
        current = now_local()
        next_midnight = (current + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        wait_seconds = max(1.0, (next_midnight - current).total_seconds())
        await asyncio.sleep(wait_seconds)
        try:
            archive_path = await asyncio.to_thread(create_data_backup)
            with archive_path.open("rb") as handle:
                await application.bot.send_document(
                    chat_id=OWNER_ID,
                    document=handle,
                    filename=archive_path.name,
                    caption=(
                        "🗄 <b>Daily data backup</b>\n"
                        f"Time: {now_local().strftime('%d/%m/%y %H:%M:%S')} IST\n"
                        "Contents: data/ folder only\n"
                        "Retention: latest 3 ZIP backups"
                    ),
                    parse_mode="HTML",
                )
            log.info("Daily data backup sent: %s", archive_path)
        except Exception as exc:
            log.exception("Daily data backup failed")
            try:
                await application.bot.send_message(
                    chat_id=OWNER_ID,
                    text=f"⚠️ Daily data backup failed at {now_local().strftime('%d/%m/%y %H:%M:%S')} IST: {html.escape(str(exc)[:700])}",
                    parse_mode="HTML",
                )
            except Exception:
                log.exception("Could not notify admin about backup failure")


async def app_post_init(application: Application) -> None:
    application.bot_data["daily_backup_task"] = asyncio.create_task(
        daily_backup_loop(application), name="daily-data-backup"
    )


async def app_post_shutdown(application: Application) -> None:
    task = application.bot_data.pop("daily_backup_task", None)
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# =========================== MAIN ===========================
def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is missing. Create/regenerate it with @BotFather and set it as an environment variable.")
    init_db()
    expire_old_giveaway_codes()
    discover_repository_images()
    app = Application.builder().token(BOT_TOKEN).post_init(app_post_init).post_shutdown(app_post_shutdown).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("credits", credits_command))
    app.add_handler(CommandHandler("referral", referral_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("price", price_command))
    app.add_handler(CommandHandler("list", admin_list))
    app.add_handler(CommandHandler("grant", grant_command))
    app.add_handler(CommandHandler("ban", ban_command))
    app.add_handler(CommandHandler("unban", unban_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("rmbroadcast", rmbroadcast_command))
    app.add_handler(CommandHandler(["backup", "backupnow"], backup_command))
    app.add_handler(CommandHandler("forcech", forcech_command))
    app.add_handler(CommandHandler("french", french_command))
    app.add_handler(CommandHandler("rmchannel", rmchannel_command))
    app.add_handler(CommandHandler("codecreate", codecreate_command))
    app.add_handler(CommandHandler("codes", codes_command))
    app.add_handler(CommandHandler("codeclaims", codeclaims_command))
    app.add_handler(CommandHandler("codeoff", codeoff_command))
    app.add_handler(CommandHandler("codeexport", codeexport_command))
    app.add_handler(CommandHandler("redeem", redeem_command))
    app.add_handler(CommandHandler("users", userlist_command))
    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    log.info("MYself_SINGH Universal Link Resolver started. Data folder: %s | Timezone: Asia/Kolkata", DATA_DIR)
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
