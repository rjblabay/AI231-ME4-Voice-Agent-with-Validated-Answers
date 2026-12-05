"""Private voice history. Conversation text is context, never document evidence."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import uuid


@dataclass(frozen=True)
class Turn:
    id: str
    role: str
    content: str
    status: str
    created_at: str


class ConversationMemory:
    def __init__(self, path: str | Path, *, session_id: str = "voice"):
        if not session_id.strip():
            raise ValueError("session_id is required")
        self.path = Path(path)
        self.session_id = session_id
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS turns (
                sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
                session_id TEXT NOT NULL, role TEXT NOT NULL,
                content TEXT NOT NULL, status TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("CREATE INDEX IF NOT EXISTS turns_session ON turns(session_id, sequence)")
            db.execute("""CREATE TABLE IF NOT EXISTS personal_facts (
                session_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(session_id, key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS turn_tools (
                turn_id TEXT NOT NULL, tool_name TEXT NOT NULL, outcome TEXT NOT NULL,
                FOREIGN KEY(turn_id) REFERENCES turns(id))""")
        os.chmod(self.path, 0o600)

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def append(self, role: str, content: str, *, status: str = "complete") -> str:
        if role not in ("user", "assistant") or status not in ("complete", "partial", "failed"):
            raise ValueError("invalid turn role or status")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("turn content is required")
        turn_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute("INSERT INTO turns(id,session_id,role,content,status) VALUES (?,?,?,?,?)",
                       (turn_id, self.session_id, role, content.strip(), status))
        return turn_id

    def recent(self, *, limit: int = 16) -> tuple[Turn, ...]:
        if not 1 <= limit <= 200:
            raise ValueError("limit must be 1..200")
        with self._connect() as db:
            rows = db.execute("SELECT id,role,content,status,created_at FROM turns "
                              "WHERE session_id=? ORDER BY sequence DESC LIMIT ?",
                              (self.session_id, limit)).fetchall()
        return tuple(Turn(*row) for row in reversed(rows))

    def last_answer(self) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT content FROM turns WHERE session_id=? AND role='assistant' "
                             "AND status='complete' ORDER BY sequence DESC LIMIT 1",
                             (self.session_id,)).fetchone()
        return row[0] if row else None

    def set_fact(self, key: str, value: str) -> None:
        if key != "preferred_name" or not value.strip() or len(value) > 80:
            raise ValueError("invalid personal fact")
        with self._connect() as db:
            db.execute("INSERT INTO personal_facts(session_id,key,value) VALUES (?,?,?) "
                       "ON CONFLICT(session_id,key) DO UPDATE SET value=excluded.value, "
                       "updated_at=CURRENT_TIMESTAMP", (self.session_id, key, value.strip()))

    def get_fact(self, key: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT value FROM personal_facts WHERE session_id=? AND key=?",
                             (self.session_id, key)).fetchone()
        return row[0] if row else None

    def record_tool(self, turn_id: str, name: str, outcome: str = "returned") -> None:
        """Retain the tool event without raw responses or credentials."""
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,100}", name):
            raise ValueError("invalid tool name")
        if outcome not in ("returned", "failed"):
            raise ValueError("invalid tool outcome")
        with self._connect() as db:
            db.execute("INSERT INTO turn_tools(turn_id,tool_name,outcome) VALUES (?,?,?)",
                       (turn_id, name, outcome))

    def tools_for(self, turn_id: str) -> tuple[tuple[str, str], ...]:
        with self._connect() as db:
            return tuple(db.execute("SELECT tool_name,outcome FROM turn_tools WHERE turn_id=? "
                                    "AND turn_id IN (SELECT id FROM turns WHERE session_id=?)",
                                    (turn_id, self.session_id)).fetchall())

    def prompt_context(self, *, limit: int = 16, max_chars: int = 5000) -> str:
        if max_chars < 1:
            raise ValueError("max_chars must be positive")
        rendered = [f"{t.role.title()}{' (partial)' if t.status != 'complete' else ''}: {t.content}"
                    for t in self.recent(limit=limit)]
        while rendered and len("\n".join(rendered)) > max_chars:
            rendered.pop(0)
        return "\n".join(rendered)

    def relevant_context(self, query: str, *, recent_limit: int = 16, max_chars: int = 5000) -> str:
        """Keep recent dialogue plus a few older turns matching explicit query terms."""
        recent = self.recent(limit=recent_limit)
        words = set(re.findall(r"[a-z0-9]{3,}", query.casefold())) - {
            "what", "when", "where", "which", "that", "this", "about", "please", "could", "would", "again", "previous"
        }
        older = []
        if words:
            with self._connect() as db:
                rows = db.execute("SELECT id,role,content,status,created_at FROM turns "
                                  "WHERE session_id=? ORDER BY sequence DESC", (self.session_id,))
                recent_ids = {turn.id for turn in recent}
                matches = []
                for row in rows:
                    if row[0] in recent_ids:
                        continue
                    score = len(words & set(re.findall(r"[a-z0-9]{3,}", row[2].casefold())))
                    if score:
                        matches.append((score, Turn(*row)))
                        matches.sort(key=lambda item: -item[0])
                        del matches[4:]
                older = [turn for _, turn in matches]
            older.reverse()
        lines = [f"{turn.role.title()}{' (partial)' if turn.status != 'complete' else ''}: {turn.content}"
                 for turn in (*older, *recent)]
        while lines and len("\n".join(lines)) > max_chars:
            lines.pop(0)
        return "\n".join(lines)

    def delete(self, turn_id: str) -> bool:
        with self._connect() as db:
            db.execute("DELETE FROM turn_tools WHERE turn_id=? AND turn_id IN "
                       "(SELECT id FROM turns WHERE session_id=?)", (turn_id, self.session_id))
            result = db.execute("DELETE FROM turns WHERE id=? AND session_id=?", (turn_id, self.session_id))
        return result.rowcount == 1

    def clear(self) -> int:
        with self._connect() as db:
            db.execute("DELETE FROM turn_tools WHERE turn_id IN "
                       "(SELECT id FROM turns WHERE session_id=?)", (self.session_id,))
            result = db.execute("DELETE FROM turns WHERE session_id=?", (self.session_id,))
            db.execute("DELETE FROM personal_facts WHERE session_id=?", (self.session_id,))
        return result.rowcount

    def correct(self, turn_id: str, content: str) -> bool:
        if not content.strip():
            raise ValueError("replacement content is required")
        with self._connect() as db:
            result = db.execute("UPDATE turns SET content=? WHERE id=? AND session_id=?",
                                (content.strip(), turn_id, self.session_id))
        return result.rowcount == 1


def main():
    parser = argparse.ArgumentParser(description="Inspect or remove private voice history")
    parser.add_argument("action", choices=("list", "delete", "clear", "correct"))
    parser.add_argument("turn_id", nargs="?")
    parser.add_argument("replacement", nargs="?")
    parser.add_argument("--db", default=os.environ.get("ME4_CONVERSATION_DB", "data/onit/sessions/conversation.sqlite3"))
    parser.add_argument("--session", default=os.environ.get("ME4_SESSION_ID", "voice"))
    args = parser.parse_args()
    memory = ConversationMemory(args.db, session_id=args.session)
    if args.action == "list":
        for turn in memory.recent(limit=200):
            print(turn.created_at, turn.id, turn.role, turn.status, repr(turn.content))
    elif args.action == "delete":
        if not args.turn_id:
            parser.error("delete requires a turn ID from list")
        print("deleted" if memory.delete(args.turn_id) else "not found")
    elif args.action == "correct":
        if not args.turn_id or not args.replacement:
            parser.error("correct requires a turn ID and replacement text")
        print("corrected" if memory.correct(args.turn_id, args.replacement) else "not found")
    else:
        print("deleted", memory.clear(), "turns")


if __name__ == "__main__":
    main()
