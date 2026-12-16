"""聊天记录：sqlite，存在 ~/.homellm/homellm.db，所有设备共用。

两张表：conversations（对话：标题、模型、置顶、归档）和 messages（消息：角色、正文、思考、统计、附件）。
stats 和 attachments 存成 JSON 文本，读出来时还原。
"""

import json
import sqlite3
import time
import uuid
from pathlib import Path

from .. import config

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
# 老版本建的库缺这些列，打开时补上
_OLD_DB_LACKS = {
    "conversations": {"pinned": "INTEGER NOT NULL DEFAULT 0", "archived": "INTEGER NOT NULL DEFAULT 0"},
    "messages": {"attachments": "TEXT"},
}


def _short(text: str, n: int) -> str:
    return text.strip().replace("\n", " ")[:n]


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or config.DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL;" + _SCHEMA)
        for table, cols in _OLD_DB_LACKS.items():
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for col in cols.keys() - have:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {cols[col]}")
        self.db.commit()

    def _run(self, sql: str, *args) -> sqlite3.Cursor:
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    @staticmethod
    def default_title(first_message: str) -> str:
        """对话的临时标题：第一条用户消息的前 30 字。模型答完后会换成它起的标题。"""
        return _short(first_message, 30) or "新对话"

    # ---- 会话 ----
    def list_conversations(self) -> list[dict]:
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT id, title, model, created, updated, pinned, archived FROM conversations "
                "ORDER BY pinned DESC, updated DESC"
            )
        ]

    def create_conversation(self, model: str | None = None, title: str = "新对话") -> dict:
        cid, now = uuid.uuid4().hex[:12], time.time()
        self._run(
            "INSERT INTO conversations (id, title, model, created, updated) VALUES (?,?,?,?,?)",
            cid,
            title,
            model,
            now,
            now,
        )
        return self.get_conversation(cid)

    def get_conversation(self, cid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone()
        return {**dict(r), "messages": self.messages(cid)} if r else None

    def delete_conversation(self, cid: str) -> bool:
        return self._run("DELETE FROM conversations WHERE id=?", cid).rowcount > 0

    def update_conversation(
        self,
        cid: str,
        *,
        title: str | None = None,
        model: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> dict | None:
        sets = {
            "title": title and _short(title, 60),
            "model": model,
            "pinned": pinned if pinned is None else int(pinned),
            "archived": archived if archived is None else int(archived),
        }
        sets = {k: v for k, v in sets.items() if v not in (None, "")}
        if sets:
            self._run(
                f"UPDATE conversations SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                *sets.values(),
                cid,
            )
        return self.get_conversation(cid)

    # ---- 消息 ----
    def messages(self, cid: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT id, role, content, reasoning, stats, attachments, created FROM messages "
            "WHERE conv_id=? ORDER BY id",
            (cid,),
        )
        return [
            {
                **dict(r),
                "stats": json.loads(r["stats"]) if r["stats"] else None,
                "attachments": json.loads(r["attachments"]) if r["attachments"] else [],
            }
            for r in rows
        ]

    def truncate_from(self, cid: str, mid: int) -> int:
        """删掉这条及之后的所有消息（编辑用）。返回删了几条。"""
        return self._run("DELETE FROM messages WHERE conv_id=? AND id>=?", cid, mid).rowcount

    def drop_trailing_assistant(self, cid: str) -> int:
        """把末尾的模型回复删掉，留到最后一条用户消息。"""
        return self._run(
            "DELETE FROM messages WHERE conv_id=? AND id > COALESCE("
            "(SELECT MAX(id) FROM messages WHERE conv_id=? AND role='user'), 0)",
            cid,
            cid,
        ).rowcount

    def add_message(
        self,
        cid: str,
        role: str,
        content: str,
        reasoning: str | None = None,
        stats: dict | None = None,
        attachments: list | None = None,
    ) -> int:
        now = time.time()
        first_user = (
            role == "user"
            and not self.db.execute(
                "SELECT 1 FROM messages WHERE conv_id=? AND role='user'", (cid,)
            ).fetchone()
        )
        mid = self.db.execute(
            "INSERT INTO messages (conv_id, role, content, reasoning, stats, attachments, created) VALUES (?,?,?,?,?,?,?)",
            (
                cid,
                role,
                content,
                reasoning,
                json.dumps(stats) if stats else None,
                json.dumps(attachments, ensure_ascii=False) if attachments else None,
                now,
            ),
        ).lastrowid
        if first_user:
            self.db.execute("UPDATE conversations SET title=? WHERE id=?", (self.default_title(content), cid))
        self._run("UPDATE conversations SET updated=? WHERE id=?", now, cid)
        return mid
