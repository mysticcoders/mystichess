"""Chess.com Published-Data API client with archive caching."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx

from .cache import Cache

API = "https://api.chess.com/pub"
DRAW_CODES = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
ECO_HEADER = re.compile(r'\[ECO "([^"]+)"\]')


def normalize_game_id(value: str) -> str:
    """Accept either a game id like 'daily/374840447' or a full chess.com game URL."""
    value = value.strip().rstrip("/")
    return value.split("/game/", 1)[-1]


def result_for(code: str) -> str:
    """Map a Chess.com per-player result code to win, loss or draw."""
    if code == "win":
        return "win"
    return "draw" if code in DRAW_CODES else "loss"


def opening_name(game: dict[str, Any]) -> str | None:
    """Readable opening name taken from the tail of the Chess.com opening URL."""
    url = game.get("eco")
    if not url:
        return None
    return url.rsplit("/", 1)[-1].replace("-", " ")


def summarize(game: dict[str, Any], username: str) -> dict[str, Any]:
    """One list_games row, described from the given player's side of the board."""
    user = username.lower()
    color = "white" if game["white"]["username"].lower() == user else "black"
    me, opponent = game[color], game["black" if color == "white" else "white"]
    eco = ECO_HEADER.search(game.get("pgn", ""))
    return {
        "game_id": normalize_game_id(game["url"]),
        "url": game["url"],
        "date": datetime.fromtimestamp(game.get("end_time", 0), timezone.utc).strftime("%Y-%m-%d"),
        "color": color,
        "opponent": opponent["username"],
        "opponent_rating": opponent.get("rating"),
        "player_rating": me.get("rating"),
        "result": result_for(me["result"]),
        "result_detail": me["result"] if me["result"] != "win" else opponent["result"],
        "time_class": game.get("time_class"),
        "time_control": game.get("time_control"),
        "eco": eco.group(1) if eco else None,
        "opening": opening_name(game),
    }


def archive_is_final(archive_url: str, now: datetime) -> bool:
    """A monthly archive stops changing once its month is over (UTC)."""
    year, month = (int(part) for part in archive_url.rstrip("/").split("/")[-2:])
    return (year, month) < (now.year, now.month)


class ChessCom:
    """Fetches a player's games, newest first, reusing cached months that can no longer change."""

    def __init__(self, cache: Cache, user_agent: str) -> None:
        """Keep the cache and the User-Agent that Chess.com asks API clients to send."""
        self._cache = cache
        self._headers = {"User-Agent": user_agent, "Accept": "application/json"}

    async def _get(self, client: httpx.AsyncClient, url: str) -> dict[str, Any]:
        """GET one API document, turning HTTP failures into errors that name the status and URL."""
        response = await client.get(url)
        if response.status_code != 200:
            raise RuntimeError(f"Chess.com API returned HTTP {response.status_code} for {url}: {response.text[:200]}")
        return response.json()

    async def recent_games(
        self, username: str, limit: int, result: str | None = None, time_class: str | None = None
    ) -> list[dict[str, Any]]:
        """Walk monthly archives from newest to oldest until limit matching standard-chess games are found."""
        user = username.lower()
        now = datetime.now(timezone.utc)
        found: list[dict[str, Any]] = []
        async with httpx.AsyncClient(headers=self._headers, timeout=30) as client:
            archives = (await self._get(client, f"{API}/player/{user}/games/archives"))["archives"]
            for archive_url in reversed(archives):
                if archive_is_final(archive_url, now) and self._cache.has_archive(archive_url):
                    games = self._cache.archive_games(archive_url)
                else:
                    games = (await self._get(client, archive_url))["games"]
                    self._cache.store_archive(archive_url, user, games)
                    games = sorted(games, key=lambda g: g.get("end_time", 0), reverse=True)
                for game in games:
                    if game.get("rules") != "chess" or not game.get("pgn"):
                        continue
                    summary = summarize(game, user)
                    if result and summary["result"] != result:
                        continue
                    if time_class and summary["time_class"] != time_class:
                        continue
                    found.append(summary)
                    if len(found) >= limit:
                        return found
        return found
