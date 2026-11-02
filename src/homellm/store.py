"""聊天记录：sqlite，存在 ~/.homellm/homellm.db，所有设备共用。"""
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

HOME = Path(os.environ.get("HOMELLM_HOME", Path.home() / ".homellm"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT,
  created REAL NOT NULL, updated REAL NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, reasoning TEXT,
  stats TEXT, attachments TEXT, created REAL NOT NULL,
  FOREIGN KEY(conv_id) REFERENCES conversations(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id, id);
"""


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or HOME / "homellm.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self):
        """老库补列。"""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(conversations)")}
        for col in ("pinned", "archived"):
            if col not in cols:
                self.db.execute(f"ALTER TABLE conversations ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        mcols = {r[1] for r in self.db.execute("PRAGMA table_info(messages)")}
        if "attachments" not in mcols:
            self.db.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
        self.db.commit()

    # ---- 会话 ----
    def list_conversations(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, title, model, created, updated, pinned, archived FROM conversations "
            "ORDER BY pinned DESC, updated DESC").fetchall()
        return [dict(r) for r in rows]

    def create_conversation(self, model: str | None = None, title: str = "新对话") -> dict:
        now = time.time()
        cid = uuid.uuid4().hex[:12]
        self.db.execute(
            "INSERT INTO conversations (id, title, model, created, updated) VALUES (?,?,?,?,?)",
            (cid, title, model, now, now))
        self.db.commit()
        return self.get_conversation(cid)

    def get_conversation(self, cid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        if not r:
            return None
        conv = dict(r)
        conv["messages"] = self.messages(cid)
        return conv

    def delete_conversation(self, cid: str) -> bool:
        cur = self.db.execute("DELETE FROM conversations WHERE id=?", (cid,))
        self.db.commit()
        return cur.rowcount > 0

    def update_conversation(self, cid: str, *, title: str | None = None,
                            pinned: bool | None = None, archived: bool | None = None) -> dict | None:
        sets, vals = [], []
        if title is not None:
            t = title.strip().replace("\n", " ")[:60]
            if t:
                sets.append("title=?"); vals.append(t)
        if pinned is not None:
            sets.append("pinned=?"); vals.append(int(pinned))
        if archived is not None:
            sets.append("archived=?"); vals.append(int(archived))
        if sets:
            self.db.execute(f"UPDATE conversations SET {', '.join(sets)} WHERE id=?", (*vals, cid))
            self.db.commit()
        return self.get_conversation(cid)

    def set_model(self, cid: str, model: str) -> None:
        self.db.execute("UPDATE conversations SET model=? WHERE id=?", (model, cid))
        self.db.commit()

    # ---- 消息 ----
    def messages(self, cid: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, role, content, reasoning, stats, attachments, created FROM messages "
            "WHERE conv_id=? ORDER BY id", (cid,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["stats"] = json.loads(d["stats"]) if d["stats"] else None
            d["attachments"] = json.loads(d["attachments"]) if d["attachments"] else []
            out.append(d)
        return out

    def truncate_from(self, cid: str, mid: int) -> int:
        """删掉这条及之后的所有消息（编辑 / 重新生成用）。返回删了几条。"""
        cur = self.db.execute("DELETE FROM messages WHERE conv_id=? AND id>=?", (cid, mid))
        self.db.commit()
        return cur.rowcount

    def drop_trailing_assistant(self, cid: str) -> int:
        """把末尾连续的模型回复删掉，留到最后一条用户消息。"""
        msgs = self.messages(cid)
        n = 0
        while msgs and msgs[-1]["role"] == "assistant":
            self.db.execute("DELETE FROM messages WHERE id=?", (msgs.pop()["id"],))
            n += 1
        self.db.commit()
        return n

    def add_message(self, cid: str, role: str, content: str,
                    reasoning: str | None = None, stats: dict | None = None,
                    attachments: list | None = None) -> int:
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO messages (conv_id, role, content, reasoning, stats, attachments, created) "
            "VALUES (?,?,?,?,?,?,?)",
            (cid, role, content, reasoning, json.dumps(stats) if stats else None,
             json.dumps(attachments, ensure_ascii=False) if attachments else None, now))
        # 第一条用户消息当标题
        if role == "user":
            n = self.db.execute(
                "SELECT COUNT(*) FROM messages WHERE conv_id=? AND role='user'", (cid,)
            ).fetchone()[0]
            if n == 1:
                title = content.strip().replace("\n", " ")[:30] or "新对话"
                self.db.execute("UPDATE conversations SET title=? WHERE id=?", (title, cid))
        self.db.execute("UPDATE conversations SET updated=? WHERE id=?", (now, cid))
        self.db.commit()
        return cur.lastrowid
