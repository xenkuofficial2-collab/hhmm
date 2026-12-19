from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path


class TranslationMemory:
    """Local translation cache.

    One long-lived connection (WAL mode) with bulk lookups and a single commit per batch.
    The previous version opened a new connection for every line and committed after every
    write, which meant tens of thousands of disk syncs before and during a translation run.
    """

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=NORMAL")
            self._connection.execute("""
                CREATE TABLE IF NOT EXISTS translations (
                    source_hash TEXT NOT NULL,
                    source_language TEXT NOT NULL,
                    target_language TEXT NOT NULL,
                    source_text TEXT NOT NULL,
                    target_text TEXT NOT NULL,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (source_hash, source_language, target_language)
                )
            """)
            self._connection.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._connection.close()
            except sqlite3.Error:
                pass

    @staticmethod
    def _hash(text: str, context: str = "") -> str:
        material = text.strip() + "\0" + context.strip()
        return hashlib.sha256(material.encode("utf-8", "surrogatepass")).hexdigest()

    def get(self, source: str, source_language: str, target_language: str, context: str = "") -> str | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT target_text FROM translations WHERE source_hash=? AND source_language=? AND target_language=?",
                (self._hash(source, context), source_language, target_language),
            ).fetchone()
        return row[0] if row else None

    def get_many(
        self, items: list[tuple[str, str]], source_language: str, target_language: str,
    ) -> list[str | None]:
        """Look up many ``(source, context)`` pairs with one lock and one connection."""
        results: list[str | None] = []
        with self._lock:
            execute = self._connection.execute
            for source, context in items:
                row = execute(
                    "SELECT target_text FROM translations WHERE source_hash=? AND source_language=? AND target_language=?",
                    (self._hash(source, context), source_language, target_language),
                ).fetchone()
                results.append(row[0] if row else None)
        return results

    _UPSERT = (
        "INSERT INTO translations(source_hash, source_language, target_language, source_text, target_text) "
        "VALUES(?,?,?,?,?) ON CONFLICT(source_hash, source_language, target_language) "
        "DO UPDATE SET target_text=excluded.target_text, updated_at=CURRENT_TIMESTAMP"
    )

    def put(self, source: str, target: str, source_language: str, target_language: str, context: str = "") -> None:
        self.put_many([(source, target, context)], source_language, target_language)

    def put_many(
        self, items: list[tuple[str, str, str]], source_language: str, target_language: str,
    ) -> None:
        """Store many ``(source, target, context)`` rows in a single transaction."""
        if not items:
            return
        rows = [
            (self._hash(source, context), source_language, target_language, source, target)
            for source, target, context in items
        ]
        with self._lock:
            self._connection.executemany(self._UPSERT, rows)
            self._connection.commit()
