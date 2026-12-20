"""SQLite cache for Chess.com games and engine evaluations."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    url TEXT PRIMARY KEY,
    game_id TEXT NOT NULL,
    username TEXT NOT NULL,
    archive TEXT NOT NULL,
    end_time INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS games_by_id ON games (game_id);
CREATE INDEX IF NOT EXISTS games_by_archive ON games (archive, end_time DESC);
CREATE TABLE IF NOT EXISTS archives (
    url TEXT PRIMARY KEY,
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS evals (
    fen TEXT NOT NULL,
    depth INTEGER NOT NULL,
    multipv INTEGER NOT NULL,
    root_move TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (fen, depth, multipv, root_move)
);
"""


class Cache:
    """Thin wrapper over one SQLite file; every method is a single short statement."""

    def __init__(self, path: str) -> None:
        """Open (and create if needed) the database at path; ':memory:' is allowed for tests."""
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._db.commit()

    def store_archive(self, archive_url: str, username: str, games: list[dict[str, Any]]) -> None:
        """Save every game of one monthly archive and mark the archive as fetched."""
        rows = [
            (g["url"], g["url"].split("/game/", 1)[-1], username.lower(), archive_url, g.get("end_time", 0), json.dumps(g))
            for g in games
        ]
        with self._db:
            self._db.executemany(
                "INSERT OR REPLACE INTO games (url, game_id, username, archive, end_time, data) VALUES (?, ?, ?, ?, ?, ?)",
                rows,
            )
            self._db.execute(
                "INSERT OR REPLACE INTO archives (url, fetched_at) VALUES (?, ?)", (archive_url, int(time.time()))
            )

    def has_archive(self, archive_url: str) -> bool:
        """True if this monthly archive has been fetched before."""
        row = self._db.execute("SELECT 1 FROM archives WHERE url = ?", (archive_url,)).fetchone()
        return row is not None

    def archive_games(self, archive_url: str) -> list[dict[str, Any]]:
        """Cached games of one monthly archive, newest first."""
        rows = self._db.execute(
            "SELECT data FROM games WHERE archive = ? ORDER BY end_time DESC", (archive_url,)
        ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def game(self, game_id: str) -> tuple[dict[str, Any], str] | None:
        """Look up one cached game by id; returns the raw Chess.com record and the user it was fetched for."""
        row = self._db.execute("SELECT data, username FROM games WHERE game_id = ?", (game_id,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else None

    def get_eval(self, fen: str, depth: int, multipv: int, root_move: str) -> list[dict[str, Any]] | None:
        """Cached engine lines for a position searched with exactly these settings, or None."""
        row = self._db.execute(
            "SELECT data FROM evals WHERE fen = ? AND depth = ? AND multipv = ? AND root_move = ?",
            (fen, depth, multipv, root_move),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def put_eval(self, fen: str, depth: int, multipv: int, root_move: str, lines: list[dict[str, Any]]) -> None:
        """Store engine lines for a position."""
        with self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO evals (fen, depth, multipv, root_move, data) VALUES (?, ?, ?, ?, ?)",
                (fen, depth, multipv, root_move, json.dumps(lines)),
            )
