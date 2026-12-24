"""SQLite implementation of the bot's repository methods (same names and results as bot/database/models.py)."""
import sqlite3
import threading
import time
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, username TEXT, display_name TEXT,
  role TEXT NOT NULL DEFAULT 'member', registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  is_banned INTEGER NOT NULL DEFAULT 0, muted_until TEXT, memory_enabled INTEGER NOT NULL DEFAULT 1,
  active_chat INTEGER, active_until REAL);
CREATE TABLE IF NOT EXISTS admins (user_id INTEGER PRIMARY KEY, added_by INTEGER NOT NULL,
  added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS groups (group_id INTEGER PRIMARY KEY, title TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS user_memory (user_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
  updated_at REAL NOT NULL, PRIMARY KEY (user_id, key));
CREATE TABLE IF NOT EXISTS conversation_history (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS history_user_idx ON conversation_history (user_id, id DESC);
CREATE TABLE IF NOT EXISTS daily_usage (user_id INTEGER NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day));
CREATE TABLE IF NOT EXISTS moderation_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER, action TEXT,
  target_id INTEGER, detail TEXT, success INTEGER, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS pending_actions (token TEXT PRIMARY KEY, actor_id INTEGER, target_id INTEGER,
  group_id INTEGER, expires_at REAL);
CREATE TABLE IF NOT EXISTS bot_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_providers (name TEXT PRIMARY KEY, model TEXT, last_ok TEXT, last_error TEXT, error_at TEXT);
CREATE TABLE IF NOT EXISTS game_players (user_id INTEGER PRIMARY KEY, display_name TEXT,
  points INTEGER NOT NULL DEFAULT 0, ttt_wins INTEGER NOT NULL DEFAULT 0, ttt_losses INTEGER NOT NULL DEFAULT 0,
  ttt_draws INTEGER NOT NULL DEFAULT 0, rps_wins INTEGER NOT NULL DEFAULT 0, rps_losses INTEGER NOT NULL DEFAULT 0,
  rps_draws INTEGER NOT NULL DEFAULT 0, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS game_matches (match_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, game TEXT NOT NULL,
  result TEXT NOT NULL, points INTEGER NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
"""
TABLES = ("users", "admins", "groups", "user_memory", "conversation_history", "daily_usage",
          "moderation_logs", "bot_settings", "api_providers",
          "game_players", "game_matches")  # pending confirmations are not saved

# The only method names the HTTP API will run.
METHODS = frozenset("""get_setting set_setting delete_setting upsert_user get_user set_banned set_muted_until
set_memory_enabled activate is_active add_history history clear_history set_memory memories delete_memory add_admin
remove_admin is_admin admins reserve_usage release_usage usage_on usage_total usage_top counts save_group log logs
create_pending take_pending provider_ok provider_error export_all
record_match game_stats leaderboard game_rank""".split())


class Store:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()
        self.version = 0  # grows on every change; used to decide when to save

    def _q(self, sql, *args):
        before = self.conn.total_changes
        rows = [dict(r) for r in self.conn.execute(sql, args).fetchall()]
        for row in rows:
            for key in ("is_banned", "memory_enabled", "success"):
                if key in row:
                    row[key] = bool(row[key])
        if self.conn.total_changes != before:
            self.version += 1
        return rows

    def _one(self, sql, *args):
        rows = self._q(sql, *args)
        return rows[0] if rows else None

    def call(self, method, args, kwargs=None):
        if method not in METHODS:
            raise ValueError("unknown method")
        with self.lock:
            return getattr(self, method)(*args, **(kwargs or {}))

    def dump(self):
        with self.lock:
            return self.version, self.export_all()

    def load(self, data):
        with self.lock:
            for table in TABLES:
                columns = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                for row in data.get(table, []):
                    names = [n for n in row if n in columns]  # column names are checked against the schema
                    self.conn.execute(f"INSERT OR REPLACE INTO {table} ({','.join(names)}) "
                                      f"VALUES ({','.join('?' * len(names))})", [row[n] for n in names])

    def export_all(self):
        return {t: [dict(r) for r in self.conn.execute(f"SELECT * FROM {t}")] for t in TABLES}

    # settings
    def get_setting(self, key, default=None):
        row = self._one("SELECT value FROM bot_settings WHERE key=?", key)
        return row["value"] if row else default

    def set_setting(self, key, value):
        self._q("INSERT INTO bot_settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, str(value))

    def delete_setting(self, key):
        self._q("DELETE FROM bot_settings WHERE key=?", key)

    # users
    def upsert_user(self, user_id, username, name, role):
        old = self.get_user(user_id)
        # Skip the write when nothing changed, so idle chatter does not create saves.
        if not old or (old["username"], old["display_name"], old["role"]) != (username, name, role):
            self._q("INSERT INTO users (user_id,username,display_name,role) VALUES (?,?,?,?) ON CONFLICT(user_id) "
                    "DO UPDATE SET username=excluded.username, display_name=excluded.display_name, role=excluded.role",
                    user_id, username, name, role)
        return self.get_user(user_id)

    def get_user(self, user_id):
        return self._one("SELECT * FROM users WHERE user_id=?", user_id)

    def set_banned(self, user_id, banned):
        self._q("INSERT INTO users (user_id,is_banned) VALUES (?,?) ON CONFLICT(user_id) "
                "DO UPDATE SET is_banned=excluded.is_banned", user_id, int(banned))

    def set_muted_until(self, user_id, until):
        self._q("INSERT INTO users (user_id,muted_until) VALUES (?,?) ON CONFLICT(user_id) "
                "DO UPDATE SET muted_until=excluded.muted_until", user_id, until)

    def set_memory_enabled(self, user_id, enabled):
        self._q("UPDATE users SET memory_enabled=? WHERE user_id=?", int(enabled), user_id)

    def activate(self, user_id, chat_id, seconds):
        self._q("UPDATE users SET active_chat=?, active_until=? WHERE user_id=?", chat_id, time.time() + seconds, user_id)

    def is_active(self, user_id, chat_id):
        return self._one("SELECT 1 AS ok FROM users WHERE user_id=? AND active_chat=? AND active_until>?",
                         user_id, chat_id, time.time()) is not None

    # history and memory
    def add_history(self, user_id, role, content, keep=40):
        self._q("INSERT INTO conversation_history (user_id,role,content) VALUES (?,?,?)", user_id, role, content)
        self._q("DELETE FROM conversation_history WHERE user_id=? AND id NOT IN (SELECT id FROM conversation_history "
                "WHERE user_id=? ORDER BY id DESC LIMIT ?)", user_id, user_id, keep)

    def history(self, user_id, limit=12):
        rows = self._q("SELECT id,role,content FROM conversation_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
                       user_id, limit)
        return rows[::-1]

    def clear_history(self, user_id):
        self._q("DELETE FROM conversation_history WHERE user_id=?", user_id)

    def set_memory(self, user_id, key, value):
        self._q("INSERT OR REPLACE INTO user_memory VALUES (?,?,?,?)", user_id, key, value, time.time())

    def memories(self, user_id):
        return self._q("SELECT key,value FROM user_memory WHERE user_id=? ORDER BY updated_at", user_id)

    def delete_memory(self, user_id):
        self._q("DELETE FROM user_memory WHERE user_id=?", user_id)

    # admins
    def add_admin(self, user_id, added_by):
        self._q("INSERT OR IGNORE INTO admins (user_id,added_by) VALUES (?,?)", user_id, added_by)
        self._q("UPDATE users SET role='admin' WHERE user_id=?", user_id)

    def remove_admin(self, user_id):
        found = self.is_admin(user_id)
        self._q("DELETE FROM admins WHERE user_id=?", user_id)
        self._q("UPDATE users SET role='member' WHERE user_id=?", user_id)
        return found

    def is_admin(self, user_id):
        return self._one("SELECT 1 AS ok FROM admins WHERE user_id=?", user_id) is not None

    def admins(self):
        return self._q("SELECT a.user_id,u.display_name FROM admins a LEFT JOIN users u USING (user_id) ORDER BY a.added_at")

    # usage
    def reserve_usage(self, user_id, day, limit):
        limit = 2_000_000_000 if limit is None else limit
        used = self.usage_on(user_id, day)
        if used >= limit:
            return False
        self._q("INSERT INTO daily_usage VALUES (?,?,1) ON CONFLICT(user_id,day) DO UPDATE SET count=count+1", user_id, day)
        return True

    def release_usage(self, user_id, day):
        self._q("UPDATE daily_usage SET count=count-1 WHERE user_id=? AND day=? AND count>0", user_id, day)

    def usage_on(self, user_id, day):
        row = self._one("SELECT count FROM daily_usage WHERE user_id=? AND day=?", user_id, day)
        return row["count"] if row else 0

    def usage_total(self, user_id):
        return self._one("SELECT COALESCE(SUM(count),0) AS n FROM daily_usage WHERE user_id=?", user_id)["n"]

    def usage_top(self, day, limit=10):
        return self._q("SELECT d.user_id,u.display_name,d.count FROM daily_usage d LEFT JOIN users u USING (user_id) "
                       "WHERE d.day=? AND d.count>0 ORDER BY d.count DESC LIMIT ?", day, limit)

    def counts(self, day):
        return self._one("SELECT (SELECT COUNT(*) FROM users) AS users, (SELECT COUNT(*) FROM admins) AS admins, "
                         "(SELECT COALESCE(SUM(count),0) FROM daily_usage WHERE day=?) AS replies", day)

    # groups, logs, confirmations, providers
    def save_group(self, group_id, title):
        self._q("INSERT OR REPLACE INTO groups (group_id,title) VALUES (?,?)", group_id, title)

    def log(self, actor_id, action, target_id=None, detail="", success=True):
        self._q("INSERT INTO moderation_logs (actor_id,action,target_id,detail,success) VALUES (?,?,?,?,?)",
                actor_id, action, target_id, detail[:500], int(success))
        self._q("DELETE FROM moderation_logs WHERE id <= (SELECT MAX(id) FROM moderation_logs) - 2000")

    def logs(self, limit=15):
        return self._q("SELECT * FROM moderation_logs ORDER BY id DESC LIMIT ?", limit)

    def create_pending(self, token, actor_id, target_id, group_id):
        self._q("DELETE FROM pending_actions WHERE expires_at<?", time.time())
        self._q("INSERT INTO pending_actions VALUES (?,?,?,?,?)", token, actor_id, target_id, group_id, time.time() + 60)

    def take_pending(self, token, actor_id):
        row = self._one("SELECT * FROM pending_actions WHERE token=? AND actor_id=? AND expires_at>?",
                        token, actor_id, time.time())
        if row:
            self._q("DELETE FROM pending_actions WHERE token=?", token)
        return row

    # games
    def record_match(self, match_id, user_id, name, game, result, points):
        # Values are checked first, so the column names built below can only be the six known ones.
        if game not in ("ttt", "rps") or result not in ("win", "loss", "draw") or not 0 <= points <= 10:
            raise ValueError("bad match")
        if self._one("SELECT 1 AS ok FROM game_matches WHERE match_id=?", match_id):
            return False
        column = f"{game}_{ {'win': 'wins', 'loss': 'losses', 'draw': 'draws'}[result]}"
        self.conn.execute("BEGIN")
        try:
            self._q("INSERT INTO game_matches (match_id,user_id,game,result,points) VALUES (?,?,?,?,?)",
                    match_id, user_id, game, result, points)
            self._q(f"INSERT INTO game_players (user_id,display_name,points,{column}) VALUES (?,?,?,1) "
                    "ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name, "
                    f"points=points+excluded.points, {column}={column}+1, updated_at=CURRENT_TIMESTAMP",
                    user_id, name, points)
            # Totals stay forever; only the newest match rows are kept, so the snapshot stays small.
            self._q("DELETE FROM game_matches WHERE rowid <= (SELECT MAX(rowid) FROM game_matches) - 5000")
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        return True

    def game_stats(self, user_id):
        return self._one("SELECT * FROM game_players WHERE user_id=?", user_id)

    def leaderboard(self, limit=10):
        return self._q("SELECT user_id,display_name,points FROM game_players ORDER BY points DESC, user_id LIMIT ?", limit)

    def game_rank(self, user_id):
        row = self._one("SELECT 1 + (SELECT COUNT(*) FROM game_players o WHERE o.points > g.points OR "
                        "(o.points = g.points AND o.user_id < g.user_id)) AS rank FROM game_players g WHERE g.user_id=?",
                        user_id)
        return row["rank"] if row else None

    def provider_ok(self, name, model):
        # Only record changes; a timestamp on every reply would force constant saves.
        row = self._one("SELECT model,last_ok FROM api_providers WHERE name=?", name)
        if not row or row["model"] != model or not row["last_ok"]:
            self._q("INSERT INTO api_providers (name,model,last_ok) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET "
                    "model=excluded.model, last_ok=excluded.last_ok", name, model, datetime.now(timezone.utc).isoformat())

    def provider_error(self, name, model, error):
        self._q("INSERT INTO api_providers (name,model,last_error,error_at) VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE "
                "SET model=excluded.model, last_error=excluded.last_error, error_at=excluded.error_at",
                name, model, error[:300], datetime.now(timezone.utc).isoformat())
