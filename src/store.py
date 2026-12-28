# SPDX-License-Identifier: GPL-3.0-or-later
"""SQLite persistence for conversations, messages, memories and personalities."""

import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    personality TEXT NOT NULL DEFAULT '',
    system_prompt TEXT,
    options TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}',
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL DEFAULT 'user',
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS personalities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prompt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    command TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1
);
"""


@dataclass
class Conversation:
    id: str = ""
    title: str = ""
    provider: str = ""
    model: str = ""
    personality: str = ""
    system_prompt: str | None = None  # None: use the default system prompt
    options: dict = field(default_factory=dict)
    created: float = 0.0
    updated: float = 0.0


@dataclass
class Message:
    """One turn. ``data`` holds the optional parts.

    Keys used in ``data``: thinking, tool_calls, tool_name, tool_call_id,
    is_error, images, files, model, stats, error, stopped.
    """

    role: str
    content: str = ""
    data: dict = field(default_factory=dict)
    id: int = 0
    created: float = 0.0


@dataclass
class Memory:
    id: int
    content: str
    source: str
    created: float


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        self.db.execute("PRAGMA user_version = 1")

    # Conversations

    def save_conversation(self, conv, touch=True):
        now = time.time()
        if not conv.id:
            conv.id = str(uuid.uuid4())
            conv.created = now
        if touch or not conv.updated:
            conv.updated = now
        with self.db:
            # An upsert, not REPLACE: REPLACE would cascade-delete the messages.
            self.db.execute(
                """INSERT INTO conversations VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                provider=excluded.provider, model=excluded.model,
                personality=excluded.personality,
                system_prompt=excluded.system_prompt,
                options=excluded.options, updated=excluded.updated""",
                (
                    conv.id,
                    conv.title,
                    conv.provider,
                    conv.model,
                    conv.personality,
                    conv.system_prompt,
                    json.dumps(conv.options),
                    conv.created,
                    conv.updated,
                ),
            )
        return conv

    @staticmethod
    def _conversation(row):
        values = dict(row)
        values["options"] = json.loads(values["options"])
        return Conversation(**values)

    def conversations(self, query=""):
        sql = "SELECT * FROM conversations"
        args = ()
        if query:
            escaped = re.sub(r"([\\%_])", r"\\\1", query)
            sql += (
                " WHERE title LIKE ? ESCAPE '\\' OR id IN (SELECT conversation_id"
                " FROM messages WHERE role IN ('user', 'assistant')"
                " AND content LIKE ? ESCAPE '\\')"
            )
            args = (f"%{escaped}%",) * 2
        rows = self.db.execute(sql + " ORDER BY updated DESC", args)
        return [self._conversation(row) for row in rows]

    def delete_conversation(self, conv):
        """Delete a conversation and return its messages, so it can be restored."""
        messages = self.messages(conv.id)
        with self.db:
            self.db.execute("DELETE FROM conversations WHERE id = ?", (conv.id,))
        return messages

    def restore_conversation(self, conv, messages):
        self.save_conversation(conv, touch=False)
        with self.db:
            self.db.executemany(
                "INSERT INTO messages VALUES (?,?,?,?,?,?)",
                [
                    (m.id, conv.id, m.role, m.content, json.dumps(m.data), m.created)
                    for m in messages
                ],
            )

    # Messages

    def messages(self, conversation_id):
        rows = self.db.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id",
            (conversation_id,),
        )
        return [
            Message(
                r["role"], r["content"], json.loads(r["data"]), r["id"], r["created"]
            )
            for r in rows
        ]

    def add_message(self, conversation_id, message):
        message.created = time.time()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO messages (conversation_id, role, content, data, created)"
                " VALUES (?,?,?,?,?)",
                (
                    conversation_id,
                    message.role,
                    message.content,
                    json.dumps(message.data),
                    message.created,
                ),
            )
        message.id = cursor.lastrowid
        return message

    def update_message(self, message):
        with self.db:
            self.db.execute(
                "UPDATE messages SET content = ?, data = ? WHERE id = ?",
                (message.content, json.dumps(message.data), message.id),
            )

    def truncate(self, conversation_id, message_id):
        """Delete a message and everything after it."""
        with self.db:
            self.db.execute(
                "DELETE FROM messages WHERE conversation_id = ? AND id >= ?",
                (conversation_id, message_id),
            )

    # Memories

    def memories(self):
        rows = self.db.execute("SELECT * FROM memories ORDER BY id DESC")
        return [Memory(**dict(row)) for row in rows]

    def add_memory(self, content, source="user"):
        """Store a memory. Returns False when it is empty or already known."""
        content = " ".join(content.split())
        if not content:
            return False
        with self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO memories (content, source, created)"
                " VALUES (?,?,?)",
                (content, source, time.time()),
            )
        return cursor.rowcount > 0

    def update_memory(self, memory_id, content):
        with self.db:
            self.db.execute(
                "UPDATE OR IGNORE memories SET content = ? WHERE id = ?",
                (" ".join(content.split()), memory_id),
            )

    def delete_memory(self, memory_id):
        with self.db:
            cursor = self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cursor.rowcount > 0

    def clear_memories(self):
        with self.db:
            self.db.execute("DELETE FROM memories")

    # Custom personalities

    def personalities(self):
        rows = self.db.execute("SELECT * FROM personalities ORDER BY name")
        return [dict(row) for row in rows]

    def save_personality(self, name, prompt, personality_id=None):
        personality_id = personality_id or str(uuid.uuid4())
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO personalities VALUES (?,?,?)",
                (personality_id, name, prompt),
            )
        return personality_id

    def delete_personality(self, personality_id):
        with self.db:
            self.db.execute("DELETE FROM personalities WHERE id = ?", (personality_id,))

    # MCP servers

    def mcp_servers(self):
        rows = self.db.execute("SELECT * FROM mcp_servers ORDER BY name")
        return [dict(row) for row in rows]

    def save_mcp_server(self, name, command, enabled=True, server_id=None):
        server_id = server_id or str(uuid.uuid4())
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO mcp_servers VALUES (?,?,?,?)",
                (server_id, name, command, int(enabled)),
            )
        return server_id

    def delete_mcp_server(self, server_id):
        with self.db:
            self.db.execute("DELETE FROM mcp_servers WHERE id = ?", (server_id,))
