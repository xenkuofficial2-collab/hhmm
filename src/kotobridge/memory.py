from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path


class TranslationMemory:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        with self._connect() as connection:
            connection.execute("""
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

    def _connect(self):
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _hash(text: str, context: str = "") -> str:
        material = text.strip() + "\0" + context.strip()
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def get(self, source: str, source_language: str, target_language: str, context: str = "") -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT target_text FROM translations WHERE source_hash=? AND source_language=? AND target_language=?",
                (self._hash(source, context), source_language, target_language),
            ).fetchone()
        return row[0] if row else None

    def put(self, source: str, target: str, source_language: str, target_language: str, context: str = "") -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO translations(source_hash, source_language, target_language, source_text, target_text) "
                "VALUES(?,?,?,?,?) ON CONFLICT(source_hash, source_language, target_language) "
                "DO UPDATE SET target_text=excluded.target_text, updated_at=CURRENT_TIMESTAMP",
                (self._hash(source, context), source_language, target_language, source, target),
            )
