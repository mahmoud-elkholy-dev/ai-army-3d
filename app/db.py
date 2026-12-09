"""SQLite single-database storage for the Unified Agent Office.

One SQLite database (`office.db`) in DELETE journal mode + FTS5 holds:
- agents (with single-leader invariant + quota relay fallback columns)
- sessions
- memory_items + memory_fts (unified shared + per-agent memory)
- tasks (Attention Board: waiting/working/done/failed)
- logs (dashboard + telegram + system)
- approvals (pending/approved/rejected)
- usage (tokens + estimated USD cost)
"""
import os
import hmac
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "office.db"

_lock = threading.Lock()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # Not WAL: the site and the console run on different hosts over a network disk,
    # and WAL shared memory is not safe there (it zeroed the file header twice on Dec 9).
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    with _lock, connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS halls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                name_ar TEXT NOT NULL DEFAULT '',
                icon TEXT NOT NULL DEFAULT '🏛️',
                accent_color TEXT NOT NULL DEFAULT '#22c55e',
                description TEXT NOT NULL DEFAULT '',
                lead_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS agents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL DEFAULT 'assistant',
                provider TEXT NOT NULL DEFAULT 'openai',
                model TEXT NOT NULL DEFAULT 'gpt-4o-mini',
                api_key TEXT NOT NULL DEFAULT '',
                system_prompt TEXT NOT NULL DEFAULT '',
                personality TEXT NOT NULL DEFAULT '',
                telegram_bot_token TEXT NOT NULL DEFAULT '',
                telegram_username TEXT NOT NULL DEFAULT '',
                fallback_provider TEXT NOT NULL DEFAULT '',
                fallback_model TEXT NOT NULL DEFAULT '',
                custom_base_url TEXT NOT NULL DEFAULT '',
                rank TEXT NOT NULL DEFAULT 'Captain',
                hall_id INTEGER REFERENCES halls(id) ON DELETE SET NULL,
                is_leader INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'idle',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL DEFAULT 'Default Session',
                channel TEXT NOT NULL DEFAULT 'dashboard',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'waiting'
                    CHECK (status IN ('waiting','working','done','failed')),
                assignee_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                session_id INTEGER REFERENCES sessions(id) ON DELETE SET NULL,
                channel TEXT NOT NULL DEFAULT 'dashboard',
                role TEXT NOT NULL DEFAULT 'system',
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS approvals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending','approved','rejected')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                provider TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                tokens INTEGER NOT NULL DEFAULT 0,
                cost_usd REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS commander_profile (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                name TEXT NOT NULL DEFAULT 'القائد الأعلى',
                title TEXT NOT NULL DEFAULT 'Supreme Commander',
                avatar_url TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS telegram_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                phone TEXT NOT NULL UNIQUE,
                username TEXT NOT NULL DEFAULT '',
                encrypted_session TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'DISCONNECTED',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS telegram_bots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id INTEGER REFERENCES telegram_accounts(id) ON DELETE SET NULL,
                agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                name TEXT NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                encrypted_token TEXT NOT NULL DEFAULT '',
                group_chat_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ACTIVE',
                auto_reply INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS telegram_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                bot_id INTEGER REFERENCES telegram_bots(id) ON DELETE CASCADE,
                account_id INTEGER REFERENCES telegram_accounts(id) ON DELETE CASCADE,
                direction TEXT NOT NULL DEFAULT 'IN',
                chat_id TEXT NOT NULL DEFAULT '',
                sender_name TEXT NOT NULL DEFAULT '',
                text TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS hub_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                telegram_api_id TEXT NOT NULL DEFAULT '',
                telegram_api_hash TEXT NOT NULL DEFAULT '',
                broadcast_delay_sec REAL NOT NULL DEFAULT 4.0,
                default_group_id TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS tool_connections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tool_id TEXT NOT NULL,
                name TEXT NOT NULL,
                auth_type TEXT NOT NULL DEFAULT 'api_key',
                secret_value TEXT NOT NULL DEFAULT '',
                base_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'connected',
                last_verified_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS channel_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL DEFAULT (datetime('now')),
                subscribers INTEGER NOT NULL DEFAULT 0,
                views INTEGER NOT NULL DEFAULT 0,
                videos INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS channel_feed (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                payload TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS memory_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL DEFAULT 'global'
                    CHECK (scope IN ('global','agent','session')),
                agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL,
                category TEXT NOT NULL DEFAULT 'general',
                content TEXT NOT NULL,
                tags TEXT NOT NULL DEFAULT '',
                importance INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """
        )

        # Safe forward migrations for existing databases
        _ensure_column(conn, "agents", "fallback_provider", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "agents", "fallback_model", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "agents", "custom_base_url", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "agents", "rank", "TEXT NOT NULL DEFAULT 'Captain'")
        _ensure_column(conn, "agents", "hall_id", "INTEGER REFERENCES halls(id) ON DELETE SET NULL")
        _ensure_column(conn, "agents", "office_token", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "halls", "lead_agent_id", "INTEGER REFERENCES agents(id) ON DELETE SET NULL")
        _ensure_column(conn, "logs", "session_id", "INTEGER REFERENCES sessions(id) ON DELETE SET NULL")
        conn.execute(
            "INSERT OR IGNORE INTO commander_profile (id, name, title, avatar_url) "
            "VALUES (1, 'القائد الأعلى', 'Supreme Commander', '')"
        )
        conn.execute("INSERT OR IGNORE INTO hub_settings (id) VALUES (1)")
        if conn.execute("SELECT COUNT(*) FROM halls").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO halls (name, name_ar, icon, accent_color, description) VALUES (?,?,?,?,?)",
                [
                    ("HQ Command", "قاعة القيادة العليا", "⭐", "#f59e0b", "Supreme Commander & Field Generals"),
                    ("Intel & Research", "قاعة الاستخبارات والبحث", "🛰️", "#06b6d4", "Intelligence, Research & Analysis"),
                    ("Dev & Ops", "قاعة العمليات والتطوير", "⚙️", "#22c55e", "Engineering, Automation & Execution"),
                    ("Comms & Growth", "قاعة الاتصالات والتسويق", "📡", "#a855f7", "Telegram Hub, Content & Outreach"),
                ],
            )
            conn.execute("UPDATE agents SET hall_id = 1 WHERE hall_id IS NULL AND is_leader = 1")
            conn.execute("UPDATE agents SET hall_id = 2 WHERE hall_id IS NULL AND name = 'Researcher'")
            conn.execute("UPDATE agents SET hall_id = 4 WHERE hall_id IS NULL AND name = 'Writer'")
            conn.execute("UPDATE agents SET hall_id = 3 WHERE hall_id IS NULL")

        # An agent can belong to several halls. agents.hall_id stays the primary hall (rank, default).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS hall_members ("
            "agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE, "
            "hall_id INTEGER NOT NULL REFERENCES halls(id) ON DELETE CASCADE, "
            "PRIMARY KEY (agent_id, hall_id))"
        )
        conn.execute(
            "INSERT OR IGNORE INTO hall_members (agent_id, hall_id) "
            "SELECT id, hall_id FROM agents WHERE hall_id IS NOT NULL"
        )

        # FTS5 full-text index for Unified Memory
        try:
            conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                    content, tags, category,
                    content='memory_items', content_rowid='id'
                );
                CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory_items BEGIN
                    INSERT INTO memory_fts(rowid, content, tags, category)
                    VALUES (new.id, new.content, new.tags, new.category);
                END;
                CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory_items BEGIN
                    INSERT INTO memory_fts(memory_fts, rowid, content, tags, category)
                    VALUES ('delete', old.id, old.content, old.tags, old.category);
                END;
                CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE ON memory_items BEGIN
                    INSERT INTO memory_fts(memory_fts, rowid, content, tags, category)
                    VALUES ('delete', old.id, old.content, old.tags, old.category);
                    INSERT INTO memory_fts(rowid, content, tags, category)
                    VALUES (new.id, new.content, new.tags, new.category);
                END;
                """
            )
        except sqlite3.OperationalError:
            # SQLite built without FTS5; memory.py falls back to LIKE search.
            pass

        # Seed a demo leader + two specialists + initial unified memory only on a fresh DB.
        count = conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
        if count == 0:
            conn.execute(
                "INSERT INTO agents (name, role, provider, model, system_prompt, personality, is_leader) "
                "VALUES (?,?,?,?,?,?,1)",
                ("Leader", "Office manager — routes work to specialists",
                 "openai", "gpt-4o-mini",
                 "You are the office manager. Receive the request, decide which specialist should do it, and hand it off. Never do specialist work yourself if a specialist exists.",
                 "Calm, organised, decisive."),
            )
            conn.execute(
                "INSERT INTO agents (name, role, provider, model, system_prompt, personality) "
                "VALUES (?,?,?,?,?,?)",
                ("Researcher", "Researcher — finds facts and summarises sources",
                 "gemini", "gemini-2.0-flash",
                 "You are a researcher. Find accurate facts, cite sources, and summarise briefly.",
                 "Curious, precise."),
            )
            conn.execute(
                "INSERT INTO agents (name, role, provider, model, system_prompt, personality) "
                "VALUES (?,?,?,?,?,?)",
                ("Writer", "Writer — drafts clear messages, emails and posts",
                 "anthropic", "claude-sonnet-4-5",
                 "You are a writer. Draft clear, short, human-sounding text.",
                 "Clear, friendly."),
            )
            conn.execute(
                "INSERT INTO memory_items (scope, category, content, tags, importance) "
                "VALUES ('global', 'office', 'Unified Agent Office runs on one single SQLite database with shared memory across all agents and channels.', 'architecture,office', 3)"
            )
            conn.execute(
                "INSERT INTO logs (channel, role, content) VALUES ('dashboard','system','Office created with a demo leader, two specialists, and Unified Memory. Add your own API keys to go live.')"
            )


# SQL for "agents that belong to hall ?": primary hall or a membership row. Pass the hall id twice.
MEMBER_SQL = "(hall_id = ? OR id IN (SELECT agent_id FROM hall_members WHERE hall_id = ?))"


def in_hall(conn, agent_id: int, hall_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM agents WHERE id = ? AND " + MEMBER_SQL, (agent_id, hall_id, hall_id)
    ).fetchone()
    return row is not None


def hall_ids_by_agent(conn) -> dict:
    out: dict = {}
    for r in conn.execute("SELECT id, hall_id FROM agents").fetchall():
        out[r["id"]] = [r["hall_id"]] if r["hall_id"] is not None else []
    for r in conn.execute("SELECT agent_id, hall_id FROM hall_members ORDER BY hall_id").fetchall():
        if r["agent_id"] in out and r["hall_id"] not in out[r["agent_id"]]:
            out[r["agent_id"]].append(r["hall_id"])
    return out


def agent_by_token(conn, token: str):
    """Resolve an agent credential to its agent id, or None."""
    if not token:
        return None
    for r in conn.execute("SELECT id, office_token FROM agents WHERE office_token != ''").fetchall():
        if hmac.compare_digest(r["office_token"], token):
            return r["id"]
    return None


def row_to_dict(row):
    if row is None:
        return None
    d = dict(row)
    if "office_token" in d:
        d["office_token_set"] = bool(d.pop("office_token") or "")
    for key in ("api_key", "telegram_bot_token", "encrypted_token", "encrypted_session", "secret_value", "telegram_api_hash"):
        if key in d:
            if d.get(key):
                d[key + "_set"] = True
                d[key] = "***"
            else:
                d[key + "_set"] = False
                d[key] = ""
    if "is_leader" in d:
        d["is_leader"] = bool(d.get("is_leader"))
    return d


def make_leader(conn: sqlite3.Connection, agent_id: int) -> bool:
    """Set exactly one leader. Returns False if the agent does not exist."""
    cur = conn.execute("SELECT id FROM agents WHERE id = ?", (agent_id,))
    if cur.fetchone() is None:
        return False
    conn.execute("UPDATE agents SET is_leader = 0")
    conn.execute("UPDATE agents SET is_leader = 1, status='idle' WHERE id = ?", (agent_id,))
    return True


def get_db_stats() -> dict:
    with connect() as conn:
        stats = {
            "agents": conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0],
            "tasks": conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0],
            "memories": conn.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0],
            "logs": conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0],
            "approvals": conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0],
            "pending_approvals": conn.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'").fetchone()[0],
            "usage_calls": conn.execute("SELECT COUNT(*) FROM usage").fetchone()[0],
            "total_tokens": conn.execute("SELECT COALESCE(SUM(tokens), 0) FROM usage").fetchone()[0],
            "total_cost_usd": round(float(conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM usage").fetchone()[0]), 6),
            "db_path": str(DB_PATH),
            "db_size_bytes": os.path.getsize(DB_PATH) if DB_PATH.exists() else 0,
        }
    return stats


def export_db_snapshot() -> dict:
    with connect() as conn:
        return {
            "stats": get_db_stats(),
            "agents": [row_to_dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY is_leader DESC, id").fetchall()],
            "memories": [dict(r) for r in conn.execute("SELECT * FROM memory_items ORDER BY importance DESC, id DESC").fetchall()],
            "tasks": [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id DESC").fetchall()],
            "approvals": [dict(r) for r in conn.execute("SELECT * FROM approvals ORDER BY id DESC").fetchall()],
            "logs": [dict(r) for r in conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 200").fetchall()],
            "usage": [dict(r) for r in conn.execute("SELECT * FROM usage ORDER BY id DESC LIMIT 200").fetchall()],
        }


# ---- Channel telemetry snapshots (big screen in the 3D command room) ----
def record_channel_snapshot(subscribers, views, videos, min_gap_minutes=20) -> bool:
    """Store a channel reading. Refreshes the newest row inside the gap window."""
    if subscribers is None and views is None and videos is None:
        return False
    values = (int(subscribers or 0), int(views or 0), int(videos or 0))
    with _lock, connect() as conn:
        row = conn.execute("SELECT id, ts FROM channel_snapshots ORDER BY id DESC LIMIT 1").fetchone()
        if row is not None:
            try:
                last = datetime.fromisoformat(str(row["ts"]).replace("Z", "+00:00")).replace(tzinfo=timezone.utc)
            except ValueError:
                last = None
            if last is not None and datetime.now(timezone.utc) - last < timedelta(minutes=min_gap_minutes):
                conn.execute(
                    "UPDATE channel_snapshots SET subscribers=?, views=?, videos=? WHERE id=?",
                    (*values, row["id"]),
                )
                return False
        conn.execute(
            "INSERT INTO channel_snapshots (subscribers, views, videos) VALUES (?,?,?)", values
        )
        conn.execute(
            "DELETE FROM channel_snapshots WHERE id NOT IN "
            "(SELECT id FROM channel_snapshots ORDER BY id DESC LIMIT 5000)"
        )
        return True


def latest_channel_snapshot():
    with connect() as conn:
        row = conn.execute("SELECT * FROM channel_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def channel_history(hours=168, limit=600):
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    with connect() as conn:
        rows = conn.execute(
            "SELECT ts, subscribers, views, videos FROM channel_snapshots "
            "WHERE ts >= ? ORDER BY id ASC LIMIT ?",
            (cutoff, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def upsert_channel_memory(content: str) -> None:
    """Keep one global memory row holding the current channel figures."""
    with _lock, connect() as conn:
        row = conn.execute(
            "SELECT id FROM memory_items WHERE tags LIKE '%channel-live%' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE memory_items SET content=?, updated_at=datetime('now') WHERE id=?",
                (content, row["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO memory_items (scope, agent_id, category, content, tags, importance) "
                "VALUES ('global', NULL, 'channel', ?, 'channel-live', 3)",
                (content,),
            )


def save_channel_feed(payload_json: str) -> None:
    """Store the newest pushed channel feed (channel meta + recent uploads)."""
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO channel_feed (id, payload, updated_at) VALUES (1, ?, datetime('now')) "
            "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, updated_at=excluded.updated_at",
            (payload_json,),
        )


def get_channel_feed():
    with connect() as conn:
        row = conn.execute("SELECT payload, updated_at FROM channel_feed WHERE id=1").fetchone()
    return dict(row) if row else None
