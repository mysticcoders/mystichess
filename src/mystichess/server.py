"""MCP server exposing the five mystichess tools over streamable HTTP."""

from __future__ import annotations

import functools
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import chess
import chess.engine
import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from . import analysis
from .cache import Cache
from .chesscom import ChessCom, normalize_game_id, summarize
from .config import Settings
from .engine import Engine

INSTRUCTIONS = """\
Chess coaching over the player's own Chess.com games. Stockfish decides what is best; you explain why.

Review flow: list_games -> find_critical_moments -> for each moment show the position (FEN and board_url)
and ask the player what they would play and why. Do not reveal anything under a moment's 'spoiler' key
until they have answered. Then call evaluate_move on their answer and compare it with the engine's best
line in plain terms: the threat that was missed, the plan, the pattern. Finish with one or two recurring themes.

Evaluations are from the player's side in game tools, and from the side to move in analyze_position and
evaluate_move (see eval_pov). Positive is good for that side.
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True)


def clamp(value: int, low: int, high: int) -> int:
    """Keep a caller-supplied number inside the range the server is willing to run."""
    return max(low, min(high, value))


def reported(tool: Callable[..., Awaitable[dict[str, Any]]]) -> Callable[..., Awaitable[dict[str, Any]]]:
    """Turn expected failures (bad input, Chess.com or engine trouble) into tool errors that carry the real message."""

    @functools.wraps(tool)
    async def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        """Run the tool and re-raise anticipated exceptions as ToolError so the client sees why it failed."""
        try:
            return await tool(*args, **kwargs)
        except (ValueError, RuntimeError, OSError, httpx.HTTPError, chess.engine.EngineError) as error:
            raise ToolError(f"{type(error).__name__}: {error}") from error

    return wrapper


def create_server(settings: Settings) -> MCPServer:
    """Wire the cache, Chess.com client and engine into an MCP server with the five tools registered."""
    cache = Cache(settings.db_path)
    chesscom = ChessCom(cache, settings.user_agent)
    engine = Engine(settings.stockfish_path, settings.engine_threads, settings.engine_hash_mb, settings.engine_max_seconds)
    mcp = MCPServer("mystichess", instructions=INSTRUCTIONS)

    def cached_game(game_id: str) -> tuple[dict[str, Any], str]:
        """Fetch a game from the cache or explain how to get it there."""
        found = cache.game(normalize_game_id(game_id))
        if found is None:
            raise ValueError(f"Game '{game_id}' is not in the cache. Call list_games first and use a game_id it returns.")
        return found

    @mcp.tool(annotations=READ_ONLY)
    @reported
    async def list_games(
        username: str = settings.default_user,
        limit: int = 10,
        result: Literal["win", "loss", "draw"] | None = None,
        time_class: Literal["daily", "rapid", "blitz", "bullet"] | None = None,
    ) -> dict[str, Any]:
        """List a player's most recent Chess.com games, newest first, optionally filtered by result or time class.

        Each game has a game_id to pass to get_game and find_critical_moments.
        """
        games = await chesscom.recent_games(username, clamp(limit, 1, 50), result, time_class)
        return {"username": username, "count": len(games), "games": games}

    @mcp.tool(annotations=READ_ONLY)
    @reported
    async def get_game(game_id: str) -> dict[str, Any]:
        """Full record of one game: metadata, PGN, and every move with its SAN and the FEN after it."""
        record, username = cached_game(game_id)
        game = analysis.load_game(record["pgn"])
        return {**summarize(record, username), "pgn": record["pgn"], "moves": analysis.move_list(game)}

    @mcp.tool(annotations=READ_ONLY)
    @reported
    async def analyze_position(fen: str, depth: int = 18, multipv: int = 3) -> dict[str, Any]:
        """Stockfish's top lines for a position: move, evaluation and the first moves of each line.

        Evaluations are from the side to move's point of view.
        """
        return await analysis.analyze_position(
            engine, cache, fen, clamp(depth, 1, settings.max_depth), clamp(multipv, 1, 5)
        )

    @mcp.tool(annotations=READ_ONLY)
    @reported
    async def find_critical_moments(game_id: str, threshold_cp: int = 150, max_moments: int = 5) -> dict[str, Any]:
        """Find the player's moves in a game where their evaluation dropped the most.

        Each moment gives the position before the move and the move played. The engine's answer is under
        'spoiler': ask the player what they would play before reading it out. The first call on a game runs
        the engine over every position and can take a minute or more; later calls come from the cache.
        """
        record, username = cached_game(game_id)
        summary = summarize(record, username)
        game = analysis.load_game(record["pgn"])
        color = chess.WHITE if summary["color"] == "white" else chess.BLACK
        started = time.monotonic()
        positions, engine_calls, capped = await analysis.analyze_game(engine, cache, game, settings.game_depth)
        found = analysis.find_moments(game, positions, color, max(threshold_cp, 1), clamp(max_moments, 1, 20))
        return {
            "game_id": summary["game_id"],
            "player": username,
            "color": summary["color"],
            "result": summary["result"],
            "eval_pov": summary["color"],
            "depth": settings.game_depth,
            "positions": len(positions),
            "time_capped_positions": capped,
            "from_cache": engine_calls == 0,
            "seconds": round(time.monotonic() - started, 1),
            **found,
        }

    @mcp.tool(annotations=READ_ONLY)
    @reported
    async def evaluate_move(fen: str, move: str, depth: int = 18) -> dict[str, Any]:
        """Evaluate one candidate move (SAN or UCI) against the engine's best move in the same position.

        Returns the centipawn and win-probability loss and the engine's refutation line.
        Evaluations are from the side to move's point of view.
        """
        return await analysis.evaluate_move(engine, cache, fen, move, clamp(depth, 1, settings.max_depth))

    return mcp


def run(settings: Settings, host: str, port: int) -> None:
    """Serve the tools at /mcp on the given address until interrupted."""
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.host_allowlist(),
        allowed_origins=[],
    )
    create_server(settings).run(
        transport="streamable-http",
        host=host,
        port=port,
        transport_security=security,
    )
