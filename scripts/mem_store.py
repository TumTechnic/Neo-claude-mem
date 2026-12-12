#!/usr/bin/env python3
"""
Neo claude-mem: Zero-dependency SQLite + FTS5 persistent memory engine.

Based on concepts from thedotmack/claude-mem (Apache-2.0), rebuilt natively
for Antigravity using only the Python 3 standard library.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote

VALID_TAGS = (
    "decision",
    "bugfix",
    "architecture",
    "preference",
    "command",
    "feature",
    "discovery",
    "change",
    "session",
    "general",
)

VALID_KINDS = ("memory", "observation", "summary")

_PRIVATE_BLOCK_RE = re.compile(
    r"<private\b[^>]*>.*?</private>",
    flags=re.IGNORECASE | re.DOTALL,
)

# Conservative secret patterns redacted during automatic capture.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(sk-(?:proj-|live-|test-)?[A-Za-z0-9_\-]{16,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{20,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\b(github_pat_[A-Za-z0-9_]{20,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\b(AIza[0-9A-Za-z\-_]{30,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(AKIA[0-9A-Z]{16})\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9\-._~+/]+=*"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(
            r"(?i)\b((?:api[_-]?key|secret|token|password|passwd|pwd|auth[_-]?token)"
            r"\s*[=:]\s*['\"]?)([^\s'\",;]{6,})(['\"]?)"
        ),
        r"\1[REDACTED]\3",
    ),
)

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite database file path.

    Priority:
      1. Explicit `db_path` argument.
      2. `NEO_MEM_DB` environment variable.
      3. `PLUGIN_DATA` environment variable (`<PLUGIN_DATA>/memory.db`).
      4. Default `~/.gemini/config/plugin-data/neo-claude-mem/memory.db`.
    """
    if db_path:
        path = Path(db_path).expanduser()
    elif os.environ.get("NEO_MEM_DB"):
        path = Path(os.environ["NEO_MEM_DB"]).expanduser()
    elif os.environ.get("PLUGIN_DATA"):
        path = Path(os.environ["PLUGIN_DATA"]).expanduser() / "memory.db"
    else:
        path = (
            Path.home()
            / ".gemini"
            / "config"
            / "plugin-data"
            / "neo-claude-mem"
            / "memory.db"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def normalize_workspace(workspace: str | Path | None) -> tuple[str, str]:
    """Normalize a workspace path into `(canonical_key, display_name)`."""
    if not workspace:
        return ("global", "global")
    raw = str(workspace).strip()
    if not raw or raw.lower() == "global":
        return ("global", "global")

    # Handle file:// URIs cleanly
    if raw.lower().startswith("file://"):
        raw = unquote(raw[7:])
        if len(raw) >= 3 and raw[0] == "/" and raw[2] == ":":
            raw = raw[1:]

    normalized = raw.replace("\\", "/")
    while "//" in normalized and not normalized.startswith("//"):
        normalized = normalized.replace("//", "/")
    if len(normalized) > 1 and normalized.endswith("/"):
        if not (len(normalized) == 3 and normalized[1] == ":"):
            normalized = normalized.rstrip("/")

    display_name = normalized.rsplit("/", 1)[-1] or normalized
    if _WINDOWS_DRIVE_RE.match(normalized) or os.name == "nt":
        canonical = normalized.lower()
    else:
        canonical = normalized
    return (canonical, display_name)


def sanitize_text(text: str, *, redact_secrets: bool = True, max_len: int = 4000) -> str:
    """Strip `<private>...</private>` blocks and optionally redact secrets."""
    if not text:
        return ""
    cleaned = _PRIVATE_BLOCK_RE.sub("[PRIVATE]", text)
    if redact_secrets:
        for pattern, replacement in _SECRET_PATTERNS:
            cleaned = pattern.sub(replacement, cleaned)
    cleaned = cleaned.strip()
    if max_len and len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def _compute_content_hash(kind: str, tag: str, title: str, content: str) -> str:
    payload = "\x1f".join(
        (
            kind.strip().lower(),
            tag.strip().lower(),
            re.sub(r"\s+", " ", title.strip().lower()),
            re.sub(r"\s+", " ", content.strip().lower()),
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _normalize_files(files: Iterable[str] | None) -> list[str]:
    if not files:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in files:
        cleaned = str(item).strip().replace("\\", "/")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _build_fts_queries(raw_query: str) -> tuple[str | None, str | None]:
    """Turn arbitrary user text into safe FTS5 (AND_query, OR_query) strings."""
    tokens = re.findall(r"[0-9A-Za-z_\u00C0-\u024F\u0400-\u04FF]+", raw_query or "")
    unique_tokens: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if low in ("and", "or", "not", "near"):
            continue
        if low not in seen:
            seen.add(low)
            unique_tokens.append(tok)
    if not unique_tokens:
        return (None, None)
    # Prefix-match tokens of length >= 3 for better developer recall
    quoted = [f'"{t}"*' if len(t) >= 3 else f'"{t}"' for t in unique_tokens[:12]]
    and_q = " ".join(quoted)
    or_q = " OR ".join(quoted) if len(quoted) > 1 else None
    return (and_q, or_q)


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        files = json.loads(row["files_json"]) if row["files_json"] else []
    except (ValueError, TypeError):
        files = []
    return {
        "id": row["id"],
        "workspace": row["workspace"],
        "workspace_name": row["workspace_name"],
        "conversation_id": row["conversation_id"] or "",
        "kind": row["kind"],
        "tag": row["tag"],
        "title": row["title"],
        "content": row["content"],
        "files": files,
        "importance": row["importance"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class MemoryStore:
    """SQLite + FTS5 persistent memory store for Neo claude-mem."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = resolve_db_path(db_path)
        self.conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        self.conn.row_factory = sqlite3.Row
        self.fts_enabled = False
        self._configure_and_init()

    def _configure_and_init(self) -> None:
        cur = self.conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.execute("PRAGMA foreign_keys=ON;")

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace TEXT NOT NULL,
                workspace_name TEXT NOT NULL,
                conversation_id TEXT NOT NULL DEFAULT '',
                kind TEXT NOT NULL DEFAULT 'memory',
                tag TEXT NOT NULL DEFAULT 'general',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                files_json TEXT NOT NULL DEFAULT '[]',
                importance INTEGER NOT NULL DEFAULT 5,
                content_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_ws_created "
            "ON memories(workspace, created_at DESC, id DESC);"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_ws_imp "
            "ON memories(workspace, importance DESC, created_at DESC);"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_conv "
            "ON memories(conversation_id, created_at DESC);"
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_hash "
            "ON memories(workspace, content_hash);"
        )

        # Create FTS5 virtual table and sync triggers when supported.
        try:
            cur.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    title,
                    content,
                    tag,
                    files_json,
                    content='memories',
                    content_rowid='id',
                    tokenize='porter unicode61'
                );
                """
            )
            cur.execute(
                """
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, title, content, tag, files_json)
                    VALUES (new.id, new.title, new.content, new.tag, new.files_json);
                END;
                """
            )
            cur.execute(
                """
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, title, content, tag, files_json)
                    VALUES ('delete', old.id, old.title, old.content, old.tag, old.files_json);
                END;
                """
            )
            cur.execute(
                """
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, title, content, tag, files_json)
                    VALUES ('delete', old.id, old.title, old.content, old.tag, old.files_json);
                    INSERT INTO memories_fts(rowid, title, content, tag, files_json)
                    VALUES (new.id, new.title, new.content, new.tag, new.files_json);
                END;
                """
            )
            self.fts_enabled = True
        except sqlite3.OperationalError:
            self.fts_enabled = False

        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def save(
        self,
        *,
        workspace: str | Path | None,
        title: str,
        content: str,
        tag: str = "general",
        importance: int = 5,
        kind: str = "memory",
        conversation_id: str = "",
        files: Iterable[str] | None = None,
        redact_secrets: bool = False,
        dedup_window_seconds: int | None = 3600,
    ) -> dict[str, Any]:
        """Insert a memory or update an identical recent duplicate."""
        ws_key, ws_name = normalize_workspace(workspace)
        clean_kind = kind if kind in VALID_KINDS else "memory"
        clean_tag = tag.strip().lower() if tag else "general"
        if clean_tag not in VALID_TAGS:
            clean_tag = "general"
        clean_importance = max(1, min(10, int(importance)))

        clean_title = sanitize_text(title, redact_secrets=redact_secrets, max_len=240)
        clean_content = sanitize_text(content, redact_secrets=redact_secrets, max_len=6000)
        if not clean_title:
            clean_title = (clean_content[:80] or "Untitled memory").splitlines()[0]
        if not clean_content:
            clean_content = clean_title

        norm_files = _normalize_files(files)
        content_hash = _compute_content_hash(clean_kind, clean_tag, clean_title, clean_content)
        now_iso = utc_now_iso()

        # Check for existing duplicate
        existing = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE workspace = ? AND content_hash = ?
            ORDER BY id DESC LIMIT 1
            """,
            (ws_key, content_hash),
        ).fetchone()

        if existing is not None:
            should_dedup = True
            if dedup_window_seconds is not None:
                try:
                    prev_dt = datetime.strptime(existing["updated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc
                    )
                    cutoff = datetime.now(timezone.utc) - timedelta(seconds=dedup_window_seconds)
                    should_dedup = prev_dt >= cutoff
                except ValueError:
                    should_dedup = True

            if should_dedup:
                old_files = _normalize_files(json.loads(existing["files_json"] or "[]"))
                merged_files = _normalize_files(old_files + norm_files)
                merged_imp = max(int(existing["importance"]), clean_importance)
                self.conn.execute(
                    """
                    UPDATE memories
                    SET importance = ?, files_json = ?, updated_at = ?,
                        conversation_id = COALESCE(NULLIF(?, ''), conversation_id)
                    WHERE id = ?
                    """,
                    (
                        merged_imp,
                        json.dumps(merged_files, ensure_ascii=False),
                        now_iso,
                        conversation_id,
                        existing["id"],
                    ),
                )
                self.conn.commit()
                updated = self.conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (existing["id"],)
                ).fetchone()
                rec = _row_to_dict(updated)
                rec["deduplicated"] = True
                return rec

        cur = self.conn.execute(
            """
            INSERT INTO memories (
                workspace, workspace_name, conversation_id, kind, tag,
                title, content, files_json, importance, content_hash,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ws_key,
                ws_name,
                conversation_id or "",
                clean_kind,
                clean_tag,
                clean_title,
                clean_content,
                json.dumps(norm_files, ensure_ascii=False),
                clean_importance,
                content_hash,
                now_iso,
                now_iso,
            ),
        )
        self.conn.commit()
        inserted = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        rec = _row_to_dict(inserted)
        rec["deduplicated"] = False
        return rec

    def upsert_session_summary(
        self,
        *,
        workspace: str | Path | None,
        conversation_id: str,
        title: str,
        content: str,
        files: Iterable[str] | None = None,
        importance: int = 7,
    ) -> dict[str, Any]:
        """Create or update the single compact summary row for a conversation."""
        ws_key, ws_name = normalize_workspace(workspace)
        clean_title = sanitize_text(title, redact_secrets=True, max_len=240)
        clean_content = sanitize_text(content, redact_secrets=True, max_len=4000)
        norm_files = _normalize_files(files)
        content_hash = _compute_content_hash("summary", "session", clean_title, clean_content)
        now_iso = utc_now_iso()

        if conversation_id:
            existing = self.conn.execute(
                """
                SELECT * FROM memories
                WHERE workspace = ? AND conversation_id = ? AND kind = 'summary'
                ORDER BY id DESC LIMIT 1
                """,
                (ws_key, conversation_id),
            ).fetchone()
            if existing is not None:
                old_files = _normalize_files(json.loads(existing["files_json"] or "[]"))
                merged_files = _normalize_files(old_files + norm_files)
                self.conn.execute(
                    """
                    UPDATE memories
                    SET title = ?, content = ?, files_json = ?, importance = ?,
                        content_hash = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        clean_title,
                        clean_content,
                        json.dumps(merged_files, ensure_ascii=False),
                        max(int(existing["importance"]), int(importance)),
                        content_hash,
                        now_iso,
                        existing["id"],
                    ),
                )
                self.conn.commit()
                updated = self.conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (existing["id"],)
                ).fetchone()
                rec = _row_to_dict(updated)
                rec["updated_existing"] = True
                return rec

        rec = self.save(
            workspace=ws_key,
            title=clean_title,
            content=clean_content,
            tag="session",
            importance=importance,
            kind="summary",
            conversation_id=conversation_id,
            files=norm_files,
            redact_secrets=True,
            dedup_window_seconds=None,
        )
        rec["updated_existing"] = False
        return rec

    def get(self, ids: Iterable[int]) -> list[dict[str, Any]]:
        """Fetch full memory records for the given list of IDs."""
        clean_ids = [int(i) for i in ids]
        if not clean_ids:
            return []
        placeholders = ",".join("?" for _ in clean_ids)
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders}) ORDER BY created_at DESC, id DESC",
            clean_ids,
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def get_by_conversation(
        self,
        conversation_id: str,
        workspace: str | Path | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Fetch memories associated with a specific conversation."""
        if not conversation_id:
            return []
        clauses = ["conversation_id = ?"]
        params: list[Any] = [conversation_id]
        if workspace:
            ws_key, _ = normalize_workspace(workspace)
            clauses.append("workspace = ?")
            params.append(ws_key)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        params.append(int(limit))
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE {' AND '.join(clauses)} "
            "ORDER BY created_at ASC, id ASC LIMIT ?",
            params,
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def _build_filter_sql(
        self,
        *,
        workspace: str | Path | None = None,
        include_global: bool = True,
        tag: str | None = None,
        kind: str | None = None,
        min_importance: int = 1,
        alias: str = "m",
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if workspace is not None:
            ws_key, _ = normalize_workspace(workspace)
            if include_global and ws_key != "global":
                clauses.append(f"({alias}.workspace = ? OR {alias}.workspace = 'global')")
                params.append(ws_key)
            else:
                clauses.append(f"{alias}.workspace = ?")
                params.append(ws_key)
        if tag:
            clauses.append(f"{alias}.tag = ?")
            params.append(tag.strip().lower())
        if kind:
            clauses.append(f"{alias}.kind = ?")
            params.append(kind.strip().lower())
        if min_importance > 1:
            clauses.append(f"{alias}.importance >= ?")
            params.append(int(min_importance))
        return clauses, params

    def search(
        self,
        query: str,
        *,
        workspace: str | Path | None = None,
        include_global: bool = True,
        tag: str | None = None,
        kind: str | None = None,
        min_importance: int = 1,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Full-text FTS5 search with BM25 + importance ranking and safe fallback."""
        limit = max(1, min(200, int(limit)))
        if not query or not query.strip():
            return self.recent(
                workspace=workspace,
                include_global=include_global,
                tag=tag,
                kind=kind,
                min_importance=min_importance,
                limit=limit,
            )

        clauses, params = self._build_filter_sql(
            workspace=workspace,
            include_global=include_global,
            tag=tag,
            kind=kind,
            min_importance=min_importance,
            alias="m",
        )
        where_extra = (" AND " + " AND ".join(clauses)) if clauses else ""

        if self.fts_enabled:
            and_q, or_q = _build_fts_queries(query)
            for fts_q in (and_q, or_q):
                if not fts_q:
                    continue
                try:
                    rows = self.conn.execute(
                        f"""
                        SELECT m.*,
                               bm25(memories_fts, 4.0, 1.5, 2.0, 1.0) AS bm25_score
                        FROM memories_fts
                        JOIN memories m ON m.id = memories_fts.rowid
                        WHERE memories_fts MATCH ?{where_extra}
                        ORDER BY (bm25_score - (m.importance * 0.25)) ASC,
                                 m.created_at DESC, m.id DESC
                        LIMIT ?
                        """,
                        [fts_q, *params, limit],
                    ).fetchall()
                    if rows:
                        return [_row_to_dict(r) for r in rows]
                except sqlite3.OperationalError:
                    continue

        # Fallback: case-insensitive LIKE search across title, content, tag, files_json
        like_term = f"%{query.strip()}%"
        like_clause = (
            "(m.title LIKE ? OR m.content LIKE ? OR m.tag LIKE ? OR m.files_json LIKE ?)"
        )
        all_clauses = [like_clause, *clauses]
        rows = self.conn.execute(
            f"""
            SELECT m.* FROM memories m
            WHERE {' AND '.join(all_clauses)}
            ORDER BY m.importance DESC, m.created_at DESC, m.id DESC
            LIMIT ?
            """,
            [like_term, like_term, like_term, like_term, *params, limit],
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def recent(
        self,
        *,
        workspace: str | Path | None = None,
        include_global: bool = True,
        tag: str | None = None,
        kind: str | None = None,
        min_importance: int = 1,
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Return most recent memories matching the optional filters."""
        limit = max(1, min(200, int(limit)))
        clauses, params = self._build_filter_sql(
            workspace=workspace,
            include_global=include_global,
            tag=tag,
            kind=kind,
            min_importance=min_importance,
            alias="m",
        )
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT m.* FROM memories m
            {where_sql}
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        return [_row_to_dict(r) for r in rows]

    def timeline(
        self,
        *,
        anchor_id: int | None = None,
        query: str | None = None,
        workspace: str | Path | None = None,
        before: int = 5,
        after: int = 5,
    ) -> dict[str, Any]:
        """Return chronological memories surrounding an anchor ID or top query hit."""
        before = max(0, min(50, int(before)))
        after = max(0, min(50, int(after)))

        anchor_row: sqlite3.Row | None = None
        if anchor_id is not None:
            anchor_row = self.conn.execute(
                "SELECT * FROM memories WHERE id = ?", (int(anchor_id),)
            ).fetchone()
        elif query:
            hits = self.search(query, workspace=workspace, limit=1)
            if hits:
                anchor_row = self.conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (hits[0]["id"],)
                ).fetchone()
        else:
            recent_items = self.recent(workspace=workspace, limit=1)
            if recent_items:
                anchor_row = self.conn.execute(
                    "SELECT * FROM memories WHERE id = ?", (recent_items[0]["id"],)
                ).fetchone()

        if anchor_row is None:
            return {"anchor_id": anchor_id, "items": []}

        scope_ws = anchor_row["workspace"]
        if workspace is not None:
            ws_key, _ = normalize_workspace(workspace)
            scope_ws = ws_key

        before_rows = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE workspace = ? AND (created_at < ? OR (created_at = ? AND id < ?))
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (scope_ws, anchor_row["created_at"], anchor_row["created_at"], anchor_row["id"], before),
        ).fetchall()

        after_rows = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE workspace = ? AND (created_at > ? OR (created_at = ? AND id > ?))
            ORDER BY created_at ASC, id ASC
            LIMIT ?
            """,
            (scope_ws, anchor_row["created_at"], anchor_row["created_at"], anchor_row["id"], after),
        ).fetchall()

        ordered = list(reversed(before_rows)) + [anchor_row] + list(after_rows)
        return {
            "anchor_id": anchor_row["id"],
            "workspace": scope_ws,
            "items": [_row_to_dict(r) for r in ordered],
        }

    def delete(self, ids: Iterable[int]) -> int:
        """Delete memories by ID. Returns number of deleted rows."""
        clean_ids = [int(i) for i in ids]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        cur = self.conn.execute(
            f"DELETE FROM memories WHERE id IN ({placeholders})", clean_ids
        )
        self.conn.commit()
        return cur.rowcount

    def stats(self, workspace: str | Path | None = None) -> dict[str, Any]:
        """Return memory database statistics."""
        clauses, params = self._build_filter_sql(
            workspace=workspace, include_global=False, alias="m"
        )
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        total = self.conn.execute(
            f"SELECT COUNT(*) AS c FROM memories m {where_sql}", params
        ).fetchone()["c"]

        by_tag = {
            r["tag"]: r["c"]
            for r in self.conn.execute(
                f"SELECT tag, COUNT(*) AS c FROM memories m {where_sql} GROUP BY tag ORDER BY c DESC",
                params,
            ).fetchall()
        }
        by_kind = {
            r["kind"]: r["c"]
            for r in self.conn.execute(
                f"SELECT kind, COUNT(*) AS c FROM memories m {where_sql} GROUP BY kind ORDER BY c DESC",
                params,
            ).fetchall()
        }
        by_workspace = [
            {"workspace": r["workspace"], "name": r["workspace_name"], "count": r["c"]}
            for r in self.conn.execute(
                f"SELECT workspace, MIN(workspace_name) AS workspace_name, COUNT(*) AS c FROM memories m {where_sql} "
                "GROUP BY workspace ORDER BY c DESC LIMIT 20",
                params,
            ).fetchall()
        ]
        bounds = self.conn.execute(
            f"SELECT MIN(created_at) AS oldest, MAX(created_at) AS newest FROM memories m {where_sql}",
            params,
        ).fetchone()
        db_size = self.db_path.stat().st_size if self.db_path.exists() else 0

        return {
            "db_path": str(self.db_path),
            "db_size_bytes": db_size,
            "fts5_enabled": self.fts_enabled,
            "total": total,
            "oldest": bounds["oldest"],
            "newest": bounds["newest"],
            "by_kind": by_kind,
            "by_tag": by_tag,
            "workspaces": by_workspace,
        }

    def export_data(self, workspace: str | Path | None = None) -> dict[str, Any]:
        """Export memories as a JSON-serializable dict."""
        clauses, params = self._build_filter_sql(
            workspace=workspace, include_global=False, alias="m"
        )
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.conn.execute(
            f"SELECT m.* FROM memories m {where_sql} ORDER BY m.created_at ASC, m.id ASC",
            params,
        ).fetchall()
        return {
            "schema_version": 1,
            "exported_at": utc_now_iso(),
            "count": len(rows),
            "memories": [_row_to_dict(r) for r in rows],
        }

    def import_data(
        self,
        payload: dict[str, Any] | list[dict[str, Any]],
        *,
        workspace_override: str | Path | None = None,
    ) -> dict[str, int]:
        """Import memories from an exported JSON structure, deduplicating automatically."""
        records = payload["memories"] if isinstance(payload, dict) and "memories" in payload else payload
        if not isinstance(records, list):
            raise ValueError("Invalid import JSON: expected list or object with 'memories' key.")
        imported = 0
        deduplicated = 0
        for item in records:
            if not isinstance(item, dict):
                continue
            ws = workspace_override if workspace_override is not None else item.get("workspace", "global")
            rec = self.save(
                workspace=ws,
                title=str(item.get("title", "")),
                content=str(item.get("content", "")),
                tag=str(item.get("tag", "general")),
                importance=int(item.get("importance", 5)),
                kind=str(item.get("kind", "memory")),
                conversation_id=str(item.get("conversation_id", "")),
                files=item.get("files") or [],
                redact_secrets=False,
                dedup_window_seconds=None,
            )
            if rec.get("deduplicated"):
                deduplicated += 1
            else:
                imported += 1
        return {"imported": imported, "deduplicated": deduplicated}

    def prune(
        self,
        *,
        workspace: str | Path | None = None,
        max_age_days: int | None = None,
        max_importance: int = 4,
        keep_latest: int = 500,
        dedup_only: bool = False,
    ) -> dict[str, int]:
        """Deduplicate exact copies and prune old/low-importance observation noise."""
        deleted_dups = 0
        deleted_old = 0
        deleted_overflow = 0

        ws_filter = ""
        ws_params: list[Any] = []
        if workspace is not None:
            ws_key, _ = normalize_workspace(workspace)
            ws_filter = " AND workspace = ?"
            ws_params = [ws_key]

        # 1. Remove exact duplicate hashes keeping the newest row per (workspace, content_hash)
        cur = self.conn.execute(
            f"""
            DELETE FROM memories
            WHERE id NOT IN (
                SELECT MAX(id) FROM memories GROUP BY workspace, content_hash
            ){ws_filter}
            """,
            ws_params,
        )
        deleted_dups = cur.rowcount

        if not dedup_only:
            # 2. Remove old low-importance observations
            if max_age_days is not None and max_age_days >= 0:
                cutoff = (
                    datetime.now(timezone.utc) - timedelta(days=int(max_age_days))
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur = self.conn.execute(
                    f"""
                    DELETE FROM memories
                    WHERE kind = 'observation'
                      AND importance <= ?
                      AND created_at < ?{ws_filter}
                    """,
                    [int(max_importance), cutoff, *ws_params],
                )
                deleted_old = cur.rowcount

            # 3. Cap total low-importance observations per workspace
            if keep_latest and keep_latest > 0:
                cur = self.conn.execute(
                    f"""
                    DELETE FROM memories
                    WHERE kind = 'observation'
                      AND importance <= ?
                      AND id NOT IN (
                          SELECT id FROM memories
                          WHERE kind = 'observation'{ws_filter}
                          ORDER BY importance DESC, created_at DESC, id DESC
                          LIMIT ?
                      ){ws_filter}
                    """,
                    [int(max_importance), *ws_params, int(keep_latest), *ws_params],
                )
                deleted_overflow = cur.rowcount

        self.conn.commit()
        return {
            "deleted_duplicates": deleted_dups,
            "deleted_old": deleted_old,
            "deleted_overflow": deleted_overflow,
            "total_deleted": deleted_dups + deleted_old + deleted_overflow,
        }

    def build_session_context(
        self,
        workspace: str | Path | None,
        *,
        max_pinned: int = 8,
        max_summaries: int = 4,
        max_recent: int = 6,
        max_chars: int = 3800,
    ) -> str | None:
        """Build a compact Markdown memory index for SessionStart context injection.

        Returns None if there are no relevant memories for the workspace.
        """
        ws_key, ws_name = normalize_workspace(workspace)

        # High-value saved memories (architecture, decisions, preferences, bugfixes)
        pinned_rows = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE (workspace = ? OR workspace = 'global')
              AND kind = 'memory'
              AND importance >= 6
            ORDER BY CASE WHEN workspace = ? THEN 0 ELSE 1 END,
                     importance DESC, updated_at DESC, id DESC
            LIMIT ?
            """,
            (ws_key, ws_key, int(max_pinned)),
        ).fetchall()

        # Recent session summaries for this workspace
        summary_rows = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE workspace = ? AND kind = 'summary'
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (ws_key, int(max_summaries)),
        ).fetchall()

        # Recent notable observations / other memories not already listed
        seen_ids = {r["id"] for r in pinned_rows} | {r["id"] for r in summary_rows}
        recent_rows_raw = self.conn.execute(
            """
            SELECT * FROM memories
            WHERE workspace = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (ws_key, int(max_recent) + len(seen_ids) + 4),
        ).fetchall()
        recent_rows = [r for r in recent_rows_raw if r["id"] not in seen_ids][: int(max_recent)]

        if not pinned_rows and not summary_rows and not recent_rows:
            return None

        lines: list[str] = [
            f"## Neo claude-mem — Persistent Memory (`{ws_name}`)",
            "",
        ]

        if pinned_rows:
            lines.append("### Key Decisions & Knowledge")
            for r in pinned_rows:
                date_s = (r["updated_at"] or r["created_at"])[:10]
                scope_note = " [global]" if r["workspace"] == "global" and ws_key != "global" else ""
                snippet = " ".join(r["content"].split())
                if len(snippet) > 160:
                    snippet = snippet[:157].rstrip() + "..."
                lines.append(
                    f"- `#{r['id']}` [{r['tag']}|p{r['importance']}]{scope_note} ({date_s}) "
                    f"**{r['title']}** — {snippet}"
                )
            lines.append("")

        if summary_rows:
            lines.append("### Recent Session Summaries")
            for r in summary_rows:
                date_s = (r["updated_at"] or r["created_at"])[:10]
                snippet = " ".join(r["content"].split())
                if len(snippet) > 220:
                    snippet = snippet[:217].rstrip() + "..."
                lines.append(f"- `#{r['id']}` ({date_s}) **{r['title']}** — {snippet}")
            lines.append("")

        if recent_rows:
            lines.append("### Recent Activity Index")
            for r in recent_rows:
                date_s = (r["created_at"] or "")[:10]
                lines.append(
                    f"- `#{r['id']}` [{r['tag']}] ({date_s}) {r['title']}"
                )
            lines.append("")

        lines.append(
            "_Tip: Use the `neo-mem` skill (`search`, `timeline`, `get`, `save`) "
            "to inspect full details by `#ID` or record durable project decisions._"
        )

        text = "\n".join(lines).strip()
        if len(text) > max_chars:
            text = text[: max_chars - 4].rstrip() + "\n..."
        return text
